"""Exercise a fresh copy twice with no host directories, PATH or network."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from . import LIBRARIES, VERSION, digest, require

FORMATS = ("sv", "v", "rtlil", "gates")
STD = "examples/std/LimitStage.xdl"
ROOT = ("--library-root", "stdlib")


def checked(raw, n):
    lines = raw.splitlines()
    require(len(lines) == n + 1 and
            json.loads(lines[-1]) == dict(checked=n, engine="interpreter", samples=n, status="ok"),
            "incomplete simulation")


def arithmetic(name, width):
    for data in range(1 << width):
        value = data - (1 << width) if data >= (1 << (width - 1)) else data
        if name == "XExtend":
            expected = dict(zero_ext=data, sign_ext=value % (1 << (width + 3)))
        else:
            clipped = min(max(value, -128), 127)
            expected = dict(low_bits=data % 256, saturated=clipped % 256, clipped=int(value != clipped))
        yield dict(inputs=dict(data_in=data), expect=expected)


def slot(width):
    mask = (1 << width) - 1
    # Reset, receive, stall, replace, drain, reset while full.
    full, word = 0, 0
    for i, (rst, valid, data, ready) in enumerate((
            (1, 1, 1, 0), (0, 1, mask, 0), (0, 1, 0, 0), (0, 1, 0, 1),
            (0, 1, mask, 1), (0, 0, 0, 1), (0, 1, mask, 0), (1, 1, 0, 1))):
        row = dict(inputs=dict(rst=rst, valid_in=valid, data_in=data, ready_out=ready))
        if i:
            row["before"] = dict(ready_in=int(not full or ready), valid_out=full, data_out=word)
        if rst:
            full, word = 0, 0
        elif ready or not full:
            full = valid
            if valid:
                word = data
        yield dict(row, expect=dict(ready_in=int(not full or ready), valid_out=full, data_out=word))


def scope(root, run):
    defaults = {"XStored": {"W": 8}, "XExtend": {"W": 8, "E": 3}, "XNarrow": {"W": 9, "N": 8}}
    positive = {"XStored": range(1, 17), "XExtend": (8, 16), "XNarrow": (9, 13)}
    negative = {"XStored": [17], "XExtend": [7, *range(9, 16), 17], "XNarrow": [8, 10, 11, 12, 14]}
    vectors = root / "boundary.jsonl"
    for name, params in defaults.items():
        top = f"stdlib/std/{name}.xdl"
        signature = json.loads(run(top, "--emit", "signature"))
        require(signature["module"] == name and signature["parameters"] == params, "default parameters")
        for w in positive[name]:
            rows = slot(w) if name == "XStored" else arithmetic(name, w)
            vectors.write_text("".join(json.dumps(row) + "\n" for row in rows))
            out = run(top, "-P", f"W={w}", "--sim", vectors.name)
            checked(out, 8 if name == "XStored" else 1 << w)
        for w in negative[name]:
            run(top, "-P", f"W={w}", "--emit", "signature", error="E_CONSTRAINT")
    run("stdlib/std/XStored.xdl", "-P", "W=0", error="E_PARAM")
    run("stdlib/std/XExtend.xdl", "-P", "E=8", error="E_CONSTRAINT")
    run("stdlib/std/XNarrow.xdl", "-P", "N=7", error="E_CONSTRAINT")

    local = root / "Legacy.xdl"
    for inputs, outputs, component, port, message in (
            (8, 16, "XExtend", "zero_ext", "E_TYPE: expected Uint(16), got Uint(11)"),
            (10, 8, "XNarrow", "low_bits", "E_TYPE: expected Uint(9), got Uint(10)")):
        local.write_text("import std.numeric as Q\n"
                         f"module Legacy(in a: uint[{inputs}], out z: uint[{outputs}]) {{\n"
                         f"    inst x = Q.{component}(data_in = a)\n    drive z = x.{port}\n}}\n")
        run(local.name, *ROOT, error=message)
    for key, name, code in (("coding", "XMux", "E_IMPORT"), ("flow", "XCutReady", "E_VISIBILITY"),
                            ("numeric", "XRoundEven", "E_VISIBILITY")):
        local.write_text(f"import std.{key}\nmodule Legacy(in a: bit, out z: bit) {{\n"
                         f"    inst x = {key}.{name}()\n    drive z = a\n}}\n")
        run(local.name, *ROOT, error=code)


def user_library(root, run):
    top, libs = "examples/user/Use.xdl", ("--library-root", "examples/user/libs")
    run(top, error="E_IMPORT")
    first, second = (*libs, *ROOT), (*ROOT, *libs)
    sim = ("--sim", "examples/user/short.jsonl")
    trace = run(top, *libs, *sim)
    checked(trace, 2)
    for fmt in FORMATS:
        out = run(top, *first, "--emit", fmt)
        require(b"Probe" in out and run(top, *second, "--emit", fmt) == out, "root order")
    dep = root / "examples/user/libs/demo/Probe.xdl"
    old = dep.read_bytes()
    dep.write_bytes(old.replace(b"= a", b"= missing"))
    run(top, *libs, error="Probe.xdl:2:15: E_NAME")
    dep.write_bytes(old.replace(b"= a", b"= !a"))
    run(top, *libs, *sim, error="E_MISMATCH")
    dep.write_bytes(old)
    require(run(top, *second, *sim) == trace, "library recovery")


def extension(root, run, mount):
    pkg = ("--extension", "examples/stage54bind/local")
    (root / "bank.lock").write_bytes(run(*pkg, "--emit", "extension-lock"))
    args = ("examples/stage54bind/Bank.xdl", *pkg, "--extension-lock", "bank.lock")
    run(args[0], error="E_IMPORT")
    command = (*args, "--sim", "examples/stage54bind/short.jsonl")
    trace = run(*command)
    checked(trace, 4)
    bound = (*args, "--device", "lab", "--emit")
    report = json.loads(run(*bound, "binding"))
    require(report["physical_verification"] == "not_run", "false model coverage")
    sources = {str(Path(mount) / p.relative_to(root)): digest(p.read_bytes())
               for p in (root / pkg[1]).glob("*.xdl")}
    sources[args[0]] = digest((root / args[0]).read_bytes())
    require(report["sources"] == sources, "wrong absolute extension location")
    for fmt in ("sv", "v"):
        rtl = run(*bound, fmt)
        require(report["sha256"]["bound." + fmt] == digest(rtl)
                and b"LabReg physical(.CK(clk), .CLR(rst)" in rtl
                and b"LabGate physical(.F({flags[1], flags[0]})" in rtl, fmt)
    run(*bound, "gates", error="E_SELECT")
    model = root / pkg[1] / "LabReg.v"
    old = model.read_bytes()
    model.write_bytes(old + b"\n")
    run(*bound, "sv", error="E_LOCK")
    run(*command, error="E_LOCK")
    model.write_bytes(old)
    require(run(*command) == trace, "extension lock recovery")


def exercise(root, mount):
    prefix = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv",
              "--ro-bind", root, mount, "--chdir", mount, "./xdl"]
    runs = []

    def run(*args, error=None, data=b""):
        result = subprocess.run([*prefix, *args], input=data, capture_output=True, timeout=30)
        ok = (result.returncode == 1 and error.encode() in result.stderr if error else
              result.returncode == 0 and result.stdout and not result.stderr)
        require(ok, (args, result.stderr[:500]))
        compared = result.stdout
        if args[-2:] == ("--emit", "binding"):
            # Only the extension sources carry absolute paths. Their actual roots
            # and hashes are checked in extension() before accepting the run.
            prefix_path = (mount + "/examples/stage54bind/local/").encode()
            compared = compared.replace(prefix_path, b"$ROOT/examples/stage54bind/local/")
        runs.append(dict(args=list(args), exit=result.returncode, expected=error, input=digest(data),
                         output=digest(compared), diagnostic=digest(result.stderr)))
        return result.stdout

    require(run("--version") == f"xdl {VERSION}\n".encode(), "wrong version")
    top, rows = "examples/blink/next.xdl", "examples/blink/short.jsonl"
    sim = (top, "-P", "CLK_HZ=6", "--sim", rows)
    blink = run(*sim)
    checked(blink, 5)
    trace = list(map(json.loads, blink.splitlines()))
    require([r["after"]["led"] for r in trace[:-1]] == [0, 0, 0, 1, 0], "divider")
    run(top, "--sim", rows, error="E_MISMATCH: sample 4 phase=after signal=led")
    run(*sim, "--engine", "orc", error="E_TARGET")
    require(run(*sim) == blink, "recovery")
    request = dict(version=1, top=top, params={"CLK_HZ": 6}, sim=rows, stream_trace=True)
    response = json.loads(run("--session-v1", data=(json.dumps(request) + "\n").encode()))
    require(response["ok"] and response["trace"] == trace, "V1")
    timing = json.loads(run("examples/stage61/EventMeter.xdl", "--lib", "examples/stage61/Toggle.xdl",
                            "--timing", "examples/stage63/budgets.xdlt", "--emit", "timing"))
    require([(r["port"], r["register_bits"], r["min_ns"], r["max_ns"])
             for r in timing["io_budgets"] if r.get("reset")] ==
            [("rx_rst", 6, "1/10", "1/5"), ("tx_rst", 6, "1/10", "1/5")], "reset budgets")
    native = "examples/native/BlockFold.xdl"
    checked(run(native, "--sim", "examples/native/short.jsonl"), 6)
    run(STD, error="E_IMPORT")
    sources = json.loads(run(STD, *ROOT, "--emit", "sources"))
    require({r["path"] for r in sources["files"]} == LIBRARIES | {STD}
            and {r["key"] for r in sources["bindings"]} == {"std.flow", "std.numeric"}
            and all(digest((root / r["path"]).read_bytes()) == r["sha256"] for r in sources["files"]),
            "unexpected standard library dependency")
    checked(run(STD, *ROOT, "--sim", "examples/std/short.jsonl"), 10)
    for fmt in FORMATS:
        require(top.encode() in run(top, "--emit", fmt), fmt)
        require(b"BlockFold" in run(native, "--emit", fmt), fmt)
        rtl = run(STD, *ROOT, "--emit", fmt)
        require(all(key in rtl for key in (b"LimitStage", b"XStored", b"XNarrow", b"XExtend")), fmt)
    scope(root, run)
    user_library(root, run)
    extension(root, run, mount)
    return runs


def audit(kit):
    with TemporaryDirectory() as folder:
        first = exercise(shutil.copytree(kit, Path(folder) / "A"), "/kit")
        second = exercise(shutil.copytree(kit, Path(folder) / "搬迁 B"), "/独立 工程")
        require(first == second, "relocated results changed")
        return dict(packages=2, per_install=len(first), intentional_errors=sum(r["exit"] for r in first),
                    transcript=first)

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from . import digest, require


def exercise(root):
    prefix = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv",
              "--ro-bind", root, "/独立 工程", "--chdir", "/独立 工程", "./xdl"]
    runs = []

    def run(*args, error=None, data=b""):
        p = subprocess.run([*prefix, *args], input=data, capture_output=True, timeout=30)
        ok = (p.returncode == 1 and error.encode() in p.stderr if error else
              not p.returncode and p.stdout and not p.stderr)
        require(ok, (args, p.stderr[:500]))
        runs.append(dict(args=list(args), exit=p.returncode, expected=error, input=digest(data),
                         output=digest(p.stdout), diagnostic=digest(p.stderr)))
        return p.stdout
    version = json.loads((root / "release.json").read_bytes())["version"]
    require(run("--version").decode().strip() == "xdl " + version, "version")
    rows = "examples/blink/short.jsonl"
    top = "examples/blink/next.xdl"
    blink = run(top, "-P", "CLK_HZ=6", "--sim", rows)
    run(top, "--sim", rows, error="E_MISMATCH: sample 4 phase=after signal=led")
    require(run(top, "-P", "CLK_HZ=6", "--sim", rows) == blink, "param recovery")
    req = dict(version=1, top=top, params={"CLK_HZ": 6}, sim=rows, stream_trace=True)
    response = json.loads(run("--session-v1", data=(json.dumps(req) + "\n").encode()))
    require(response["ok"] and response["trace"] == list(map(json.loads, blink.splitlines())), "V1")
    timing = json.loads(run("examples/stage61/EventMeter.xdl", "--lib", "examples/stage61/Toggle.xdl",
                            "--timing", "examples/stage63/budgets.xdlt", "--emit", "timing"))
    require([(r["port"], r["register_bits"], r["min_ns"], r["max_ns"])
             for r in timing["io_budgets"] if r.get("reset")] ==
            [("rx_rst", 6, "1/10", "1/5"), ("tx_rst", 6, "1/10", "1/5")], "reset budgets")
    for args, n in [(("examples/native/BlockFold.xdl", "--sim", "examples/native/short.jsonl"), 6),
                    (("examples/std/MaskedPick.xdl", "--library-root", "stdlib",
                      "--sim", "examples/std/MaskedPick.jsonl"), 4)]:
        require(json.loads(run(*args).splitlines()[-1])["checked"] == n, args)
    probe = root / "Probe.xdl"
    user = "module Probe(in a: bit, out z: bit) {\n    drive z = a\n}\n"
    probe.write_text(user.replace("= a", "= missing"))
    run("Probe.xdl", error="Probe.xdl:2:15: E_NAME")
    probe.write_text(user)
    for fmt in ("sv", "v", "rtlil", "gates"):
        require(b"Probe" in run("Probe.xdl", "--emit", fmt), fmt)
    lib = root / "libs/demo"
    lib.mkdir(parents=True)
    dep = lib / probe.name
    probe.rename(dep)
    (lib / "logic.xdl").write_text('library Logic { export Probe from "Probe.xdl" }\n')
    (root / "Use.xdl").write_text("""import demo.logic as L
module Use(in a: bit, out z: bit) {
    inst p = L.Probe(a = a)
    drive z = p.z
}
""")
    (root / "Use.jsonl").write_text('{"inputs":{"a":1},"expect":{"z":1}}\n')
    run("Use.xdl", error="E_IMPORT")
    first = ("--library-root", "libs", "--library-root", "stdlib")
    reverse = first[2:] + first[:2]
    trace = run("Use.xdl", *first, "--sim", "Use.jsonl")
    for fmt in ("v", "sv", "rtlil", "gates"):
        out = run("Use.xdl", *first, "--emit", fmt)
        require(b"Probe" in out and run("Use.xdl", *reverse, "--emit", fmt) == out,
                "library ordering " + fmt)
    dep.write_text(user.replace("= a", "= !a"))
    run("Use.xdl", *reverse, "--sim", "Use.jsonl", error="E_MISMATCH")
    dep.write_text(user)
    require(trace == run("Use.xdl", *reverse, "--sim", "Use.jsonl"), "user lib")
    pkg = ("--extension", "examples/stage54bind/local")
    (root / "bank.lock").write_bytes(run(*pkg, "--emit", "extension-lock"))
    args = ("examples/stage54bind/Bank.xdl", *pkg, "--extension-lock", "bank.lock")
    run(args[0], error="E_IMPORT")
    command = (*args, "--sim", "examples/stage54bind/short.jsonl")
    trace = run(*command)
    require(json.loads(trace.splitlines()[-1])["checked"] == 4, "bank")
    bound = (*args, "--device", "lab", "--emit")
    report = json.loads(run(*bound, "binding"))
    require(report["physical_verification"] == "not_run", "false model coverage")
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
    require(run(*command) == trace, "stale lock recovery")
    return runs


def audit(kit):
    with TemporaryDirectory() as folder:
        a, b = Path(folder) / "A", Path(folder) / "已搬迁 B"
        one = exercise(shutil.copytree(kit, a))
        two = exercise(shutil.copytree(kit, b))
        require(one == two, "relocated results changed")
        return dict(packages=2, per_install=len(one), intentional_errors=sum(r["exit"] for r in one),
                    transcript=one)

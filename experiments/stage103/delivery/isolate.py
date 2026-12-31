"""Compile and simulate inside a read-only installation; replay captured outputs on the host."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.patchkit.isolate import checked, extension, ROOT
from experiments.stage72 import digest, require
from experiments.stage78lang.replay import call
from experiments.stage91.widths.cost import FORMATS
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import simulate

from . import VERSION


DESIGNS = {
    "Field": ("field", 7, {"bits"}, {"read_bits": "select_range"},
              dict(data=8, offset=3), dict(value=3, valid=1)),
    "readout": ("readout", 4, {"coding"},
                {"lane": "mux", "lines": "one_hot_decode", "lane.check": "index_valid", "lines.check": "index_valid"},
                dict(words=6, index=2), dict(data_out=2, one_hot=3, word_valid=1, line_valid=1)),
    "conveyor": ("conveyor", 20, {"flow", "queues"},
                 {"a": "skid", "b": "cut_ready", "c": "fifo", "c.storage": "fifo_pair", "d": "sync_fifo"},
                 dict(clk=1, rst=1, valid_in=1, data_in=8, ready_out=1),
                 dict(ready_in=1, valid_out=1, data_out=8, hops=3, counts=4)),
    "LimitStage": ("short", 10, {"flow", "numeric"}, {"limit": "narrow", "widen": "extend", "slot": "stored"},
                   dict(clk=1, rst=1, valid_in=1, data_in=9, ready_out=1),
                   dict(ready_in=1, valid_out=1, data_out=11, clipped=1)),
    "Blend": ("blend", 6, {"numeric", "bits", "queues"}, {"rnd": "round_even", "mix": "mask_merge", "pipe": "delay"},
              dict(clk=1, rst=1, advance=1, valid_in=1, data_in=10, prior=8, mask=8),
              dict(rounded=8, inexact=1, merged=8, changed=1, valid_out=1, data_out=8)),
}


def playback(top, rows, artifacts, *, designs=DESIGNS):
    """Replay the exact bytes from the namespace, not a host recompilation."""
    inputs, outputs = designs[top][-2:]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
        (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs)) + "\n" for r in rows))
        wanted = [pack(r[p], outputs) for r in rows for p in ("before", "expect") if p in r]
        for fmt, reader in FORMATS.items():
            source = "dut." + fmt
            (work / source).write_bytes(artifacts[fmt])
            call(work, "yosys", "-qp", f"{reader} {source}; hierarchy -check -top {top}; proc; check -assert; "
                 "write_verilog -noattr raw.v; synth -flatten; check -assert; write_verilog -noattr net.v")
            for design in (source if fmt in ("v", "sv") else "raw.v", "net.v"):
                got = simulate(work, design, top)
                for i, (want, actual) in enumerate(zip(wanted, got, strict=True), 1):
                    require(actual.split() == want, (top, fmt, design, i, want, actual))
    return dict(ports=outputs, observations_per_path=len(wanted), raw=sorted(artifacts), synthesized=sorted(artifacts))


def standard(root, run, top, *, designs=DESIGNS, mode="sim", suffix=".xdl"):
    stem, count, imports, paths, inputs, outputs = designs[top]
    src = f"examples/std/{top}{suffix}"
    sim = f"examples/std/{stem}.jsonl"
    args = (src, *ROOT)
    run(src, error="E_IMPORT")
    sources = json.loads(run(*args, "--emit", "sources"))
    require({row["key"] for row in sources["bindings"]} == {"std." + k for k in imports}, "wrong roots")
    hashes = {r["path"]: r["sha256"] for r in sources["files"]}
    require(src in hashes and all((p == src or p.startswith("stdlib/std/"))
                                 and digest((root / p).read_bytes()) == code for p, code in hashes.items()),
            "installed inputs")
    pins = json.loads(run(*args, "--emit", "signature"))
    for direction, layout in (("inputs", inputs), ("outputs", outputs)):
        require({k: r["width"] for k, r in pins[direction].items()} == layout, (top, direction))
    trace = run(*args, "--" + mode, sim)
    observations = list(map(json.loads, trace.splitlines()))
    rows = list(map(json.loads, (root / sim).read_bytes().splitlines()))
    require(len(rows) == count, (top, len(rows)))
    if mode == "events":
        require(len(observations) == count + 1 and observations[-1] == dict(
            engine="interpreter", status="ok", checked=count, events=count), (top, "incomplete events"))
    else:
        checked(trace, count)
    for i, row in enumerate(rows):
        expected = (dict(event=i+1, after=row["expect"]) if mode == "events"
                    else dict(sample=i+1, before=row.get("before"), after=row["expect"]))
        require(observations[i] == expected, (top, i+1, observations[i], expected))
    request = dict(version=1, top=src, library_roots=["stdlib"], stream_trace=True, emit=["netmap"])
    request[mode] = sim
    replies = list(map(json.loads, run("--session-v1", data=(json.dumps(request)+"\n").encode()*2).splitlines()))
    require([r["plan_reused"] for r in replies] == [False, True]
            and all(r["ok"] and r["trace"] == observations for r in replies), "reused plan")
    netmap = json.loads(run(*args, "--emit", "netmap"))
    require(all(r["artifacts"] == {"netmap": netmap} for r in replies), "V1 and CLI netmaps differ")
    require(netmap["sources"] == hashes and set(netmap["paths"]) == {top, *(top+"."+k for k in paths)}
            and all(("$$"+v+"$") in netmap["paths"][top+"."+k] for k, v in paths.items()), "netmap origins")
    for path, name in paths.items():
        if "." not in path:
            definition = netmap["definitions"][netmap["paths"][top + "." + path]]
            require(definition["module"] in {f"std${key}$${name}" for key in imports},
                    (top, path, definition["module"]))
    artifacts = {fmt: run(*args, "--emit", fmt) for fmt in FORMATS}
    for fmt, data in artifacts.items():
        require(digest(data) == netmap["outputs"][fmt]["sha256"], (top, fmt))
    return rows, artifacts


def exercise(root, mount):
    commands = []
    prefix = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv",
              "--ro-bind", root, mount, "--chdir", mount, "./xdl"]

    def run(*args, error=None, data=b"", notice=False):
        result = subprocess.run([*prefix, *args], input=data, capture_output=True, timeout=30)
        ok = (result.returncode == 1 and error.encode() in result.stderr if error else
              result.returncode == 0 and result.stdout and
              (b"NOTICE N_UNVERIFIED_PARAMS" in result.stderr if notice else not result.stderr))
        require(ok, (args, result.stderr[:500]))
        output = result.stdout
        if args[-2:] == ("--emit", "binding"):
            # extension() checks the actual absolute locations before comparing installations.
            output = output.replace((mount + "/examples/stage54bind/local/").encode(), b"$ROOT/")
        commands.append(dict(args=list(args), exit=result.returncode, error=error,
                             output=digest(output), diagnostic=result.stderr.decode()))
        return result.stdout

    require(run("--version") == f"xdl {VERSION}\n".encode(), "version")
    blink = "examples/blink/next.xdl"
    sim = ("--sim", "examples/blink/short.jsonl")
    run(blink, *sim, error="E_MISMATCH: sample 4 phase=after signal=led")
    checked(run(blink, "-P", "CLK_HZ=6", *sim), 5)
    run(blink, "-P", "CLK_HZ=6", *sim, "--engine", "orc", error="E_TARGET")
    checked(run("examples/native/BlockFold.xdl", "--sim", "examples/native/short.jsonl"), 6)
    timing = json.loads(run("examples/stage61/EventMeter.xdl", "--lib", "examples/stage61/Toggle.xdl",
                            "--timing", "examples/stage63/budgets.xdlt", "--emit", "timing"))
    require([(r["port"], r["register_bits"], r["min_ns"], r["max_ns"])
             for r in timing["io_budgets"] if r.get("reset")] ==
            [("rx_rst", 6, "1/10", "1/5"), ("tx_rst", 6, "1/10", "1/5")], "reset budgets")
    circuits = {name: standard(root, run, name) for name in DESIGNS}
    wide = run("stdlib/std/stored.xdl", "-P", "W=17", "--emit", "signature", notice=True)
    require(json.loads(wide)["inputs"]["data_in"]["width"] == 17, "legal unverified width")
    run("stdlib/std/narrow.xdl", "-P", "N=10", error="E_CONSTRAINT: N <= W")
    use, libs = "examples/user/Use.xdl", ("--library-root", "examples/user/libs")
    run(use, error="E_IMPORT")
    args = (use, *libs, "--sim", "examples/user/short.jsonl")
    trace = run(*args)
    checked(trace, 2)
    for fmt in FORMATS:
        emitted = run(use, *libs, *ROOT, "--emit", fmt)
        require(b"probe" in emitted and run(use, *ROOT, *libs, "--emit", fmt) == emitted, "library order")
    dep = root / "examples/user/libs/demo/probe.xdl"
    original = dep.read_bytes()
    dep.write_bytes(original.replace(b"= a", b"= missing"))
    run(*args, error="probe.xdl:2:15: E_NAME")
    dep.write_bytes(original.replace(b"= a", b"= !a"))
    run(*args, error="E_MISMATCH")
    dep.write_bytes(original)
    require(trace == run(*args), "probe rollback")
    extension(root, run, mount)
    return commands, circuits


def audit(kit):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        first, circuits = exercise(shutil.copytree(kit, root / "a"), "/kit")
        second, relocated = exercise(shutil.copytree(kit, root / "b"), "/独立 工程")
        require(first == second and circuits == relocated, "relocation drift")
        return dict(installs=2, commands=len(first), rejected=sum(r["exit"] for r in first), transcript=first,
                    hardware={k: playback(k, *v) for k, v in circuits.items()})

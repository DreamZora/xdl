"""Compare cold and incremental compiler responses without reusing the timing oracle."""
import json
import subprocess

from xdl_tools.coverage import require
from ..mac.oracle import SOURCES
from ..stage5.runner import edit
from . import HERE

FORMATS = ("v", "sv", "rtlil", "gates")
QUERY = dict(version=1, top="Mac2.xdl", libs=["Mac1.xdl", "Mul8.xdl"],
             emit=["ir", "timing", "netmap", *FORMATS])
EXTERNAL = ["board.xdlt", "reset.xdlt"]
FILES = (*SOURCES, HERE/"board.xdlt", HERE/"reset.xdlt")
TOP = SOURCES[0].read_text()
RESET = (HERE/"reset.xdlt").read_text()
INPUT = edit(RESET, "reset rst", "input rst")
INLINE = edit(TOP, "    sync rising", "    timing reset rst relative rising(clk) min 0.1ns max 0.2ns\n    sync rising")
EMPTY = TOP.partition("        inst first")[0] + """        drive weight0 = w0
        drive weight1 = w1
        drive act0 = act
        drive act1 = act
        drive sum0 = psum
        drive sum1 = psum
    }
}
"""
# Simulate an interface refactor. The old control name still exists as a data port.
MOVED = (TOP.replace("in rst: bit", "in rst: bit, in clear: bit").replace("high(rst)", "high(clear)")
         .replace("rst = rst", "rst = clear").replace("load = load0", "load = load0 | rst"))


def prepare(work):
    for path in FILES:
        (work/path.name).write_bytes(path.read_bytes())


def request(work, exe, files, ok=True, session=None):
    payload = json.dumps(dict(QUERY, timing=files)) + "\n"
    proc = subprocess.run([exe, "--session-v1"], input=payload, cwd=work, capture_output=True,
                          text=True, timeout=15)
    require(proc.returncode == int(not ok) and not proc.stderr, proc.stderr)
    clean = json.loads(proc.stdout)
    require(clean["ok"] is ok, clean.get("diagnostic"))
    if not session:
        return clean
    session.stdin.write(payload)
    session.stdin.flush()
    warm = json.loads(session.stdout.readline())
    if ok:
        require(sorted(warm["rebuilt"] + warm["reused"]) == sorted(clean["rebuilt"]), "lost definition")
        clean.update({k: warm[k] for k in ("rebuilt", "reused", "timing_rebound")})
    require(clean == warm, "incremental result changed")
    return warm


def reset(build):
    timing = build["timing"]
    require(timing == build["netmap"]["timing"], "different budgets in netmap")
    row, = [v for v in timing["io_budgets"] if v["port"] == "rst"]
    require(row["reset"] is True and row["active_high"] is True and row["register_bits"] == 96
            and row["clocked_memories"] == 0 and row["edge"] == "rising"
            and row["clock"] == "clk" and row["direction"] == "input", row)
    return row


def compare(work, programs):
    prepare(work)
    baseline = request(work, programs["scene"], EXTERNAL[:1])["artifacts"]
    external = request(work, programs["candidate"], EXTERNAL[:1])["artifacts"]
    require(baseline == external, "original scenario changed on candidate")
    (work/"reset.xdlt").write_text(INPUT)
    old = request(work, programs["scene"], EXTERNAL, False)["diagnostic"]
    require(old["code"] == "E_TIMING_TARGET", old)
    implicit = request(work, programs["input"], EXTERNAL)["artifacts"]
    require(reset(implicit)["max_ns"] == "1/5", "input budget changed")
    (work/"Mac2.xdl").write_text(MOVED)
    migrated = request(work, programs["input"], EXTERNAL)["artifacts"]["timing"]
    changed, = [io for io in migrated["io_budgets"] if io["port"] == "rst"]
    require(not changed.get("reset") and migrated["unconstrained_io"] == ["clear"],
            "the refactored input should be ordinary data")
    steps = {}
    builds = dict(scene=baseline, input=implicit)
    exe = programs["candidate"]
    with subprocess.Popen([exe, "--session-v1"], cwd=work, text=True, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        def step(name, text=RESET, top=TOP, *, rebuilt=(), rebind=True, error=None):
            (work/"Mac2.xdl").write_text(top)
            (work/"reset.xdlt").write_text(text)
            files = EXTERNAL[:1] if name == "inline" else EXTERNAL
            reply = request(work, exe, files, error is None, proc)
            if error:
                diag = reply["diagnostic"]
                require(diag["code"] == error and "artifacts" not in reply
                        and diag["primary"]["file"] == "reset.xdlt" and diag["primary"]["line"] == 2,
                        diag)
                if name in ("conflict", "wrong_edge"):
                    require(diag["secondary"]["file"] == "Mac2.xdl" and diag["secondary"]["line"] == 8,
                            diag)
                steps[name] = diag
                return
            require(reply["timing_rebound"] is rebind and reply["rebuilt"] == list(rebuilt),
                    f"unexpected cache response for {name}")
            build = reply["artifacts"]
            row = reset(build)
            times = (row["min_ns"], row["max_ns"])
            require(times == (("-10" if name == "hold" else "1/10"), ("21" if name == "setup" else "1/5")),
                    f"{name}: unexpected delay {times}")
            files = [s["file"] for s in row["sources"]]
            expected = ["Mac2.xdl"] if name == "inline" else ["reset.xdlt"]
            if name in ("duplicate", "recovered"):
                expected.insert(0, "Mac2.xdl")
            require(files == expected, files)
            if top == TOP:
                require(all(build[k] == baseline[k] for k in (*FORMATS, "ir")), "changed hardware")
            if name in ("candidate", "setup", "hold"):
                builds[name] = build
            steps[name] = dict(rebuilt=reply["rebuilt"], rebound=rebind, sources=files,
                               min_ns=times[0], max_ns=times[1])

        step("candidate", rebuilt=("Mul8", "Mac1", "Mac2"))
        step("same", rebind=False)
        step("wrong_edge", edit(RESET, "rising", "falling"), error="E_TIMING_TARGET")
        step("data", INPUT, error="E_TIMING_TARGET")
        step("empty", top=EMPTY, error="E_TIMING_TARGET")
        step("moved", top=MOVED, error="E_TIMING_TARGET")
        step("rollback", rebind=False)
        step("setup", edit(RESET, "200ps", "21ns"))
        step("hold", edit(RESET, "100ps", "-10ns"))
        step("inline", top=INLINE, rebuilt=("Mac2",))
        step("duplicate", top=INLINE)
        step("conflict", edit(RESET, "200ps", "201ps"), INLINE, error="E_TIMING_CONFLICT")
        step("recovered", top=INLINE, rebind=False)
        step("restore", rebuilt=("Mac2",))
        stdout, stderr = proc.communicate(timeout=10)
        require(proc.returncode == 1 and not stdout and not stderr, "session exit")
    require(all(implicit[k] == baseline[k] for k in (*FORMATS, "ir")), "input changed hardware")
    return builds, dict(old_input=old, moved_input=changed, uncovered=migrated["unconstrained_io"], steps=steps)

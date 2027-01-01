"""Run from the repository root with the EDA environment configured (see docs/stage-91-state.md)."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from ...evidence import read_bytes, read_json
from .cases import REVISION, ROOT, RAM_ARGS, READ, cases, ram_source, replace_once, source
from .replay import replay, require, run

ARCHIVE = Path(__file__).with_name("results.json")
DEFAULTS = {
    "published": ROOT / "target/v101/revised/published-download/kit/xdl",
    "default": ROOT / "target/v101/revised/matrix/default/release/xdl",
    "jit": ROOT / "target/v101/revised/matrix/jit/release/xdl",
}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def archived_report():
    prior = read_json(REVISION, ARCHIVE.relative_to(ROOT))
    require(json.loads(ARCHIVE.read_bytes()) == prior, "stage 91 record changed")
    return prior


def identities():
    release = read_json(REVISION, "experiments/patch_release/build.json")["package"]
    matrix = read_json(REVISION, "experiments/patch_matrix/results.json")
    require(release["commit"] == matrix["revision"], "mixed revisions")
    return {"revision": matrix["revision"], "published": release["compiler"],
            "default": matrix["hashes"]["default"], "jit": matrix["hashes"]["jit"]}


def check_executables(exes):
    ids = identities()
    for profile, exe in exes.items():
        require(hashlib.sha256(exe.read_bytes()).hexdigest() == ids[profile], profile)
        require(run(ROOT, exe, "--version").strip() == "xdl 1.0.1", profile)
    return ids


def reject(stderr, code, match):
    found = re.fullmatch(r"(case\.xdlt?):(\d+):(\d+): (E_\w+): (.+) \(end column (\d+)\)\n", stderr)
    require(found and found[4] == code and match in found[5], (code, match, stderr))
    require(int(found[2]) > 0 and 0 < int(found[3]) < int(found[6]), stderr)
    return stderr.strip()


def invoke(cwd, exes, args, *, error=None, jit=False, prefix=""):
    # Check the complete output, including any successful prefix before the first fault.
    pair = (exes["jit"],) if jit else (exes["published"], exes["default"])
    answers = []
    for exe in pair:
        r = subprocess.run((exe, "case.xdl", *args), cwd=cwd, capture_output=True, timeout=20)
        answers.append((r.returncode, r.stdout, r.stderr))
    require(len(set(answers)) == 1, ("build mismatch", args))
    rc, out, err = answers[0]
    if error:
        require(rc > 0 and out.decode() == prefix, (args, rc, out, err))
        return reject(err.decode(), *error)
    require(rc == 0 and out and not err, (args, rc, out, err))
    return out.decode()


def bits(text):
    return {"value": int(text.replace("x", "0"), 2),
            "known": int("".join("0" if c == "x" else "1" for c in text), 2)}


def vectors(case, explicit):
    rows = case.events if explicit else case.samples
    inputs = list(case.ports)
    if not explicit:
        inputs.remove("clk")
    expected, lines = [], []
    for tx, pattern in rows:
        words = dict(zip(case.outputs.split(), pattern.split(), strict=True))
        values = {p: int(q, 2) if "x" not in q else None for p, q in words.items()}
        row = {"inputs": dict(zip(inputs, tx, strict=True)), "expect": values}
        lines.append(json.dumps(row))
        expected.append({p: bits(q) for p, q in words.items()} if explicit else values)
    return "\n".join(lines) + "\n", expected


def verify_trace(case, text, explicit, engine="interpreter"):
    results = [json.loads(line) for line in text.splitlines()]
    _, outputs = vectors(case, explicit)
    field = "event" if explicit else "sample"
    count = len(outputs)
    require(results[-1] == {"checked": count, "engine": engine, field + "s": count, "status": "ok"},
            (case.name, results[-1]))
    for n, (row, q) in enumerate(zip(results[:-1], outputs, strict=True), 1):
        expected = {field: n, "after": q}
        if not explicit:
            before = outputs[n - 2].copy() if n > 1 else None
            if n > 1 and case.name in ("read_now", "rom"):
                before = q
            if n == 6 and case.name == "fifo":
                # Full exchange. Consumer ready makes producer ready before the edge.
                before["ready_in"] = 1
            expected["before"] = before
        require(row == expected, (case.name, n, row, expected))
    return count


def fixture_digest(case):
    rom = read_bytes(REVISION, "examples/storage/rom.hex").decode() if case.name == "rom" else None
    return digest(json.dumps([case.xumi, case.args, case.inputs, case.outputs, case.events, case.samples, rom]))


def exercise(cwd, exes, case):
    (cwd / "case.xdl").write_text(case.xumi)
    (cwd / "events").write_text(vectors(case, True)[0])
    # Unsupported designs receive a nonempty input. They must reject before sampling.
    (cwd / "samples").write_text(vectors(case, False)[0] if case.samples else '{"inputs":{}}\n')

    def call(*args, **opts):
        return invoke(cwd, exes, (*case.args, *args), **opts)

    ir = json.loads(call("--emit", "ir"))
    require(ir["format"] == "xdl-ir-v1" and ir["module"] == re.search(r"module (\w+)", case.xumi)[1],
            case.name)
    result = {"name": case.name, "module": ir["module"], "fixture_sha256": fixture_digest(case),
              "events": verify_trace(case, call("--events", "events", "--known-bits"), True)}
    for engine in ("interpreter", "orc"):
        jit = engine == "orc"
        opts = ("--engine", "orc") if jit else ()
        if case.samples and (not jit or case.name in ("rising", "falling")):
            result[engine] = verify_trace(case, call("--sim", "samples", *opts, jit=jit), False, engine)
        else:
            reason = ("does not support memory" if jit and case.name in
                      ("async_fifo", "released_ram", "read_old", "read_new", "read_now", "rom", "fifo")
                      else "one edge with synchronous reset")
            result[engine] = call("--sim", "samples", *opts, jit=jit, error=("E_TARGET", reason))
    if case.name == "rising":
        result["orc_without_feature"] = call("--sim", "samples", "--engine", "orc",
                                             error=("E_TARGET", "--features llvm-orc"))
        result["orc_events"] = call("--events", "events", "--engine", "orc", jit=True,
                                    error=("E_TARGET", "explicit clock events"))
    if case.name == "read_now":
        # The write will define q after the edge. Its implicit before sample is still X.
        lines = (cwd / "samples").read_text().splitlines()
        second = json.loads(lines[1])
        second["inputs"]["raddr"] = 0
        second["expect"]["q"] = 165
        (cwd / "samples").write_text(lines[0] + "\n" + json.dumps(second) + "\n")
        result["unknown_before"] = call("--sim", "samples",
                                        error=("E_UNINITIALIZED", "sample 2: unknown bits on output q"),
                                        prefix='{"after":{"q":0},"before":null,"sample":1}\n')
    result["replayed"] = {}
    for fmt in ("v", "sv", "rtlil", "gates"):
        flags = ("--emit", fmt)
        label = fmt
        if case.name == "both":
            result[fmt] = call(*flags, error=("E_TARGET", "dual-edge"))
            if fmt not in ("v", "sv"):
                continue
            flags += ("--sim-rtl",)
            label += "-behavioral"
        design = call(*flags)
        replay(cwd, case, fmt, design)
        result["replayed"][label] = digest(design)
    return result


def negatives(cwd, exes):
    ram = source("storage/ram", REVISION)
    bridge = source("clocks/level", REVISION)
    fifo = source("storage/async_fifo", REVISION)
    probes = [
        ("raw_cdc", replace_once(bridge, "sync_level sampled", "let sampled"),
         (), "E_CDC", "accessed from dst"),
        ("async_depth_3", fifo, RAM_ARGS, "E_CHANNEL", "power-of-two"),
        ("shared_direct_reset", fifo.replace("async_sync", "async"),
         (), "E_RESET", "incompatible sharing"),
        ("rom_no_image", source("storage/rom", REVISION), (), "E_IMAGE", "missing memory image"),
        ("two_writes", replace_once(ram, "write cells", "write cells(waddr,wdata,we,mask)\n        write cells"),
         (), "E_RAM", "duplicate write"),
        ("two_reads", replace_once(ram, "port result", "port dupe = " + READ + "\n        port result"),
         (), "E_RAM", "duplicate read"),
        ("ram_both", replace_once(ram, "rising", "both"), (), "E_RAM", "single active edge"),
        ("ram_direct", ram_source("read_now(cells, raddr)", "async", revision=REVISION),
         (), "E_RAM", "without direct asynchronous reset"),
        ("ram_registered", ram_source(READ, "async_sync", revision=REVISION), (), "E_RAM", "combinational read_now"),
    ]
    result = {}
    for name, text, args, code, reason in probes:
        (cwd / "case.xdl").write_text(text)
        result[name] = invoke(cwd, exes, (*args, "--emit", "ir"), error=(code, reason))
    return result


def timing(cwd, exes):
    def check(text, constraints=None, error=None):
        (cwd / "case.xdl").write_text(text)
        args = ("--emit", "timing")
        if constraints:
            (cwd / "case.xdlt").write_text(constraints)
            args += ("--timing", "case.xdlt")
        report = invoke(cwd, exes, args, error=error)
        if error:
            return report
        data = json.loads(report)
        require(data["level"] == "L0" and data["sta"] == "not_run" and
                data["clock_relations"] == "unverified", data)
        return data

    blink = source("timing/Blink", REVISION)
    board = read_bytes(REVISION, "examples/timing/board50.xdlt").decode()
    board = replace_once(board, "}", """    reset rst relative rising(clk) min -1ps max 200ps
    output led relative falling(clk) min 0ns max 8ns
}""")
    merged = check(blink, board)
    clk, = merged["clocks"]
    require(clk["period_ns"] == "20" and clk["frequency_hz"] == "50000000" and
            [s["kind"] for s in clk["sources"]] == ["attribute", "module", "file"], clk)
    budgets = {i["port"]: i for i in merged["io_budgets"]}
    require(merged["unconstrained_io"] == [] and budgets["rst"]["reset"] and
            budgets["rst"]["register_bits"] == 26 and budgets["rst"]["edge"] == "rising" and
            budgets["rst"]["min_ns"] == "-1/1000" and budgets["rst"]["max_ns"] == "1/5" and
            budgets["led"]["edge"] == "falling" and budgets["led"]["max_ns"] == "8", budgets)
    bridge = source("clocks/level", REVISION)
    opened = check(bridge + "\n// timing clock clk_src = 50MHz\n")
    require(opened["unconstrained_clocks"] == ["clk_src", "clk_dst"] and not opened["clocks"], opened)
    dual = "timing for LevelBridge { clock clk_src = 50MHz clock clk_dst = 25MHz }"
    closed = check(bridge, dual)
    require(not closed["unconstrained_clocks"] and
            {c["port"]: c["period_ns"] for c in closed["clocks"]} == {"clk_src": "20", "clk_dst": "40"},
            closed)
    return {
        "merged": merged, "comment": opened, "dual": closed,
        "conflict": check(blink, board.replace("50MHz", "40MHz"), ("E_TIMING_CONFLICT", "conflicts")),
        "reset_edge": check(blink, board.replace("rising", "falling"), ("E_TIMING_TARGET", "relative to rising")),
        "async_budget": check(bridge, dual.replace("}", "reset rst_dst_n relative falling(clk_dst) min 0ns max 2ns }"),
                              ("E_TIMING_TARGET", "recovery/removal")),
    }


def audit(exes):
    result = {"identity": check_executables(exes), "yosys": run(ROOT, "yosys", "-V").strip(),
              "iverilog": run(ROOT, "iverilog", "-V").splitlines()[0]}
    with tempfile.TemporaryDirectory() as td:
        cwd = Path(td)
        (cwd / "rom.hex").write_bytes(read_bytes(REVISION, "examples/storage/rom.hex"))
        result["designs"] = [exercise(cwd, exes, case) for case in cases()]
        result["rejected_ir"] = negatives(cwd, exes)
        result["timing"] = timing(cwd, exes)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key, path in DEFAULTS.items():
        parser.add_argument("--" + key, type=Path, default=path)
    parser.add_argument("--compare", action="store_true", help="compare with the committed evidence")
    args = parser.parse_args()
    result = audit({key: getattr(args, key).resolve() for key in DEFAULTS})
    if args.compare:
        require(result == archived_report(), "archive mismatch")
        print("stage91/state replay matches")
    else:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

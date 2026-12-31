"""Rebuild 16 candidate mappings against a fresh stage36c reference run."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from experiments.stage36a.audit import expected_init
from experiments.stage36a.oracle import FAULT_ADDRESS, FAULT_BIT, word
from experiments.stage36c import CASES, HERE as REF, SOCKET, compare, require
from experiments.stage36c.__main__ import digest, hashes, map_design, prepare, run, simulate
from experiments.stage36c.audit import check
from .word import audit, block, load

HERE = Path(__file__).resolve().parent
RAW = "read_rtlil source; hierarchy -check -top Ram; check -assert; write_json raw.json; write_verilog -noattr raw.v"


def baseline(path, tools):
    report = json.loads(path.read_bytes())
    original = json.loads((REF/"results.json").read_bytes())
    original["inputs"]["xumi"] = digest(tools["xumi"])
    require(report == original and all(report["inputs"][k] == digest(v) for k, v in tools.items()),
            "different reference, tools or inputs")
    return report


def isolate(before, after, changed):
    for key in ("Ram.xum", "data.hex", "tests.jsonl", "stimulus.txt"):
        require((before/key).read_bytes() == (after/key).read_bytes(), f"changed {key}")
    require(((before/"source").read_bytes() != (after/"source").read_bytes()) == changed,
            f"unexpected output change in {after.name}")
    maps = [json.loads((d/"netmap.json").read_bytes()) for d in (before, after)]
    # Every format's map indexes all four outputs, even in the SV/V/gates directories.
    if after.name.startswith("new-"):
        for m in maps:
            del m["outputs"]["rtlil"], m["definitions"]["Ram"]["netlists"]["rtlil"]
    require(maps[0] == maps[1], "map changed outside RTLIL")


def replay(work, netlist, model=None):
    stem = netlist.split(".")[0]
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", stem, *([model] if model else []),
        netlist, SOCKET/"bench.sv")
    text = run(work, "vvp", stem)
    (work/f"{stem}.txt").write_text(text)
    return text


def direct(work, exe, mode, writes, trial, golden):
    args = (exe, "Ram.xum", "--image", "DATA=data.hex", "--verify-map", "netmap.json", "--verify-rtlil", "source")
    require(json.loads(run(work, *args)) == dict(ok=True, top="Ram", verified=["map", "rtlil"]),
            "map verification failure")
    (work/"raw.ys").write_text(RAW+"\n")
    run(work, "yosys", "-Q", "-T", "-p", RAW)
    evidence = audit(work, mode, writes, trial)
    trace = replay(work, "raw.v")
    compare(trace, mode, writes)
    require(digest(work/"raw.txt") == golden["pins.txt"], "raw pin mismatch")
    evidence["sha256"] = {name: digest(work/name) for name in ("raw.ys", "raw.v", "raw.txt")}
    return evidence


def flip(text):
    def field(fault):
        return f".INIT_A(256'h{expected_init(fault)['INIT_A']:064x})"

    require(text.count(field(False)) == 1, "wrong physical image")
    return text.replace(field(False), field(True))


def fault(work, writes, model):
    (work/"fault.v").write_text(flip((work/"mapped.v").read_text()))
    text = replay(work, "fault.v", model)
    cycle = FAULT_ADDRESS + 2
    before = word(FAULT_ADDRESS)
    after = before ^ (1 << FAULT_BIT)
    try:
        compare(text, "new", writes)
    except ValueError as exc:
        require(str(exc) == f"{cycle} S expected {before:#06x}, got {cycle} S {after:016b}", "wrong first fault")
    else:
        raise ValueError("missed INIT fault")
    return dict(address=FAULT_ADDRESS, bit=FAULT_BIT, cycle=cycle, side="S", expected=before,
                observed=after, verilog=digest(work/"fault.v"), pins=digest(work/"fault.txt"))


def candidate(work, log):
    evidence = [s.strip() for s in log.splitlines() if s.startswith(
        ("Checking read port", "    Write port 0:", "mapping memory Ram."))]
    require(len(evidence) == 3 and "merging output FF to cell." in evidence[0]
            and evidence[1] == "Write port 0: non-transparent."
            and evidence[2] == "mapping memory Ram.cells via $__ICE40_RAM4K_", "RAM inference failed")
    cells = Counter(c["type"] for c in load(work, "mapped")["cells"].values())
    require(set(cells) <= {"SB_RAM40_4K", "SB_DFF", "SB_DFFSR", "SB_LUT4"}, "unexpected primitive")
    return dict(cells=dict(cells), evidence=evidence, flops=cells["SB_DFF"] + cells["SB_DFFSR"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--reference", required=True, type=Path, help="fresh stage36c results.json")
    cli.add_argument("--baseline", default=Path("target/release/xumi"), type=Path)
    cli.add_argument("--candidate", required=True, type=Path)
    cli.add_argument("--jobs", type=int, default=3, choices=range(1, 9))
    cli.add_argument("--compare", action="store_true")
    opts = cli.parse_args()
    ref = opts.reference.resolve(strict=True)
    compiler = opts.candidate.resolve(strict=True)
    tools = {n: Path(shutil.which(n)).resolve() for n in ("yosys", "yosys-abc", "iverilog", "vvp")}
    ice = tools["yosys"].parents[1]/"share/yosys/ice40"
    tools.update(xumi=opts.baseline.resolve(strict=True), model=ice/"cells_sim.v",
                 library=ice/"brams.txt", mapper=ice/"brams_map.v")
    tools.update({k: SOCKET/k for k in ("Ram.xum", "data.hex", "bench.sv")})
    base = baseline(ref, tools)
    files = tools | {"candidate": compiler, "reference": ref}
    inputs = {n: digest(p) for n, p in files.items()}
    parent = Path("target/stage39a")
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=parent, prefix="run-")).resolve()
    print(root, flush=True)

    def execute(case):
        mode, writes, fmt = case
        label = "-".join(case)
        before, work = ref.parent/label, root/label
        work.mkdir()
        original = base["cases"][label]
        require(hashes(before) == original["sha256"], "reference file changed")
        trial = mode == "new" and fmt == "rtlil"
        prepare(work, compiler, *case)
        isolate(before, work, trial)
        log = map_design(work, fmt)
        row = candidate(work, log) if trial else check(work, *case, log)
        row["simulation"] = compare(simulate(work, tools["model"]), mode, writes)
        row["sha256"] = hashes(work)
        for f in ("mapped.ys", "stimulus.txt", "pins.txt"):
            require(row["sha256"][f] == original["sha256"][f], f"unexpected change in {f}")
        require(trial or row == original, "control result changed")
        if row["cells"].get("SB_RAM40_4K"):
            row["init_bits"] = block(work, trial)
        if fmt == "rtlil":
            copy = work/"baseline"
            copy.mkdir()
            for name in ("source", "netmap.json", "Ram.xum", "data.hex", "early.json",
                         "coarse.json", "stimulus.txt"):
                shutil.copyfile(before/name, copy/name)
            row["baseline"] = direct(copy, tools["xumi"], mode, writes, False, original["sha256"])
            row["word"] = direct(work, compiler, mode, writes, trial, original["sha256"])
            if trial:
                row["fault"] = fault(work, writes, tools["model"])
            else:
                require(row["baseline"] == row["word"], "read_old changed")
        print(label, row["cells"], flush=True)
        return label, row

    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        cases = dict(pool.map(execute, sorted(CASES, key=lambda t: t[-1] != "rtlil")))
    require(inputs == {n: digest(p) for n, p in files.items()}, "input changed during run")
    target = root/"results.json"
    target.write_text(json.dumps(dict(inputs=inputs, cases=cases), indent=2, sort_keys=True)+"\n")
    print(target)
    if opts.compare:
        require(target.read_bytes() == (HERE/"results.json").read_bytes(), "report differs")


if __name__ == "__main__":
    main()

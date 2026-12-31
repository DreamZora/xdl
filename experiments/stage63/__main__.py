"""Change only the owner of a synchronous reset budget, then rebuild every path."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import sys
import tomllib

from experiments.stage57sta.reference import CORNERS, fingerprint, require
from experiments.stage61.__main__ import DESIGN, PKG, invoke
from extensions.ihp.sg13g2.engine.dual import intent, inventory

HERE = Path(__file__).resolve().parent
EXAMPLES = Path("examples/stage63")
PAIRS = {"EventMeter": 62, "BufferedMeter": 77}


def read(directory, name):
    return json.loads((directory/name).read_bytes())


def inspect_delivery(directory, relation, top):
    original = read(directory, "design.netmap")
    graph = read(directory, "design.ir")
    module = read(directory, "cells.json")["modules"][top]
    failures = {}
    for field, value, code in (("register_bits", 9, "E_RESET"), ("active_high", False, "E_RESET"),
                               ("clocked_memories", 1, "E_RESET"), ("reset", False, "E_BUDGET")):
        meta = deepcopy(original)
        row, = (r for r in meta["timing"]["io_budgets"] if r["port"] == "tx_rst")
        row[field] = value
        try:
            inputs = intent.resolve(meta, graph, tomllib.loads(relation.read_text()))
            inventory.inspect(module, meta, graph, *inputs)
        except ValueError as err:
            require(str(err).startswith(code + ":"), str(err))
            failures[field] = code
        else:
            raise ValueError(f"accepted changed {field}")
    return failures


def compare(command, out, top, scenario):
    work = out/top/scenario
    work.mkdir(parents=True)
    buffered = top == "BufferedMeter"
    project = Path("examples/stage64") if buffered else DESIGN
    task = [*command, project/(top+".xum"), "--lib", DESIGN/"Toggle.xum"]
    if buffered:
        task.extend(["--lib", project/"EventQueue.xum"])

    def save(name, text):
        path = work/name
        path.write_text(text)
        return path

    def run(key, file, relation, status=0, error=None):
        call = [*task, "--timing", file, "--relation", relation]
        directory = work/key
        result = invoke([*call, "--out", directory], status, error)
        if error:
            require(not directory.exists(), f"{key}: partial publish")
            return result
        invoke([*call, "--verify-report", directory/"report.json"], status)
        return read(directory, "report.json")

    old = project/"budgets.xumt"
    new = EXAMPLES/("buffered.xumt" if buffered else "budgets.xumt")
    source = project/("reviewed.toml" if scenario == "reviewed" else "related.toml")
    scene = source.read_text()
    separate, _, resets = scene.partition("[resets.tx_rst]")
    data = new.read_text()
    if scenario == "late":
        scene = scene.replace('max_ns = "0.2"', 'max_ns = "10"', 1)
        source = save("late.toml", scene)
        data = data.replace("max 0.2ns", "max 10ns", 1)
        new = save("late.xumt", data)
    clean = save("relation.toml", separate)
    status = 1 if scenario == "late" else 0
    original = run("original", old, source, status)
    candidate = run("candidate", new, clean, status)
    rows = read(work/"candidate", "design.timing")["io_budgets"]
    counts = {r["port"]: r["register_bits"] for r in rows if r.get("reset")}
    require(counts == dict(tx_rst=8 if buffered else 6, rx_rst=6), counts)
    resource = candidate["resources"]
    require(counts == Counter(resource["sync_controls"].values()), "physical control mismatch")
    require(len(resource["pairs"]) == PAIRS[top], top)

    def equivalent(report):
        for field in ("sources", "resources", "chains", "ports", "status", "unresolved", "extension", "liberty"):
            require(report[field] == original[field], (top, scenario, field))
        for name, checksum in original["artifacts"].items():
            if name.endswith((".sdc", ".ir", ".v", ".json", ".rtlil")):
                require(report["artifacts"][name] == checksum, name)
        for corner in CORNERS:
            require(report["views"][corner]["points"] == original["views"][corner]["points"], corner)

    equivalent(candidate)
    rejected = {}
    if scenario == "related":
        # Keep one budget in the original scene. It must not override an
        # explicit declaration on the other pin, even with equal values.
        partial = save("one.xumt", "".join(
            line for line in data.splitlines(keepends=True) if "reset rx_rst " not in line))
        other = save("one.toml", separate+"[resets.rx_rst]"+resets.partition("[resets.rx_rst]")[2])
        equivalent(run("mixed", partial, other))
        rejected.update(overlap=run("both", new, source, 2, "E_BUDGET"),
                        missing=run("missing", partial, clean, 2, "E_BUDGET"))
        rejected.update(inspect_delivery(work/"candidate", clean, top))
    points = {c: candidate["views"][c]["points"] for c in CORNERS}
    for view in points.values():
        affected = [p for p in view if p["status"] == "VIOLATED"]
        require(len(affected) == (counts["tx_rst"] if status else 0)
                and all(p["start"] == "tx_rst" and p["mode"] == "max" for p in affected), scenario)
        require(sum(p["status"] == "waived" for p in view) == (4 if scenario == "reviewed" else 0),
                "waiver changed")
        for pin, loads in counts.items():
            require(Counter(p["mode"] for p in view if p["start"] == pin and p["status"] != "waived")
                    == {"min": loads, "max": loads}, pin)
    return dict(top=top, scenario=scenario, loads=counts, pairs=len(resource["pairs"]),
                sdc=candidate["artifacts"]["design.sdc"], mapped=candidate["artifacts"]["mapped.v"],
                points={c: fingerprint(items) for c, items in points.items()},
                status=dict(Counter(
                    p["status"] for rows in points.values() for p in rows)), rejected=rejected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("compiler", "liberty", "out"):
        parser.add_argument("--"+arg, required=True, type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    lock = args.out/"xumi.lock"
    invoke([args.compiler, "--extension", PKG, "--emit", "extension-lock", "-o", lock])
    command = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PKG, "--locked", lock,
               "--run", "ihp.sg13g2:dual", "--", "--compiler", args.compiler, "--liberty", args.liberty]
    with ThreadPoolExecutor(3) as pool:
        jobs = [pool.submit(compare, command, args.out, top, scenario)
                for top in PAIRS for scenario in ("related", "reviewed", "late")]
        cases = [job.result() for job in jobs]
    report = dict(cases=cases, package=fingerprint(json.loads(lock.read_bytes())))
    if args.compare:
        require(report == read(HERE, "results.json"), "changed migration evidence")
    (args.out/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    for case in cases:
        print(case["top"], case["scenario"], case["status"])


if __name__ == "__main__":
    main()

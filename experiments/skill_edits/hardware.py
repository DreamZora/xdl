"""Replay independently accepted designs through ORC and all four hardware outputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage72 import require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, gate_cost, run, simulate
from experiments.stage165 import judge
from experiments.stage165.packets import DOMAINS
from experiments.stage165.trial import design
from experiments.holdout import archived
from .study import HERE, project, score


def passing_designs(answers):
    """Share offline work only for identical source bytes on the same task."""
    groups = {}
    for line in (answers / "attempts.jsonl").read_text().splitlines():
        row = json.loads(line)
        domain, task = row["domain"], row["task"]
        for event in row["events"]:
            if event["action"] != "submit" or not event["passed"] or not event["independent"]["ok"]:
                continue
            path = Path(row["id"]) / str(event["number"])
            spec = json.loads((project(domain) / task / "case.json").read_text())
            files = tuple((p.name, p.read_bytes()) for p in sorted((answers / path).glob("*.xum")))
            require([name for name, _ in files] == sorted(spec["edit"]), path)
            groups.setdefault((domain, task, files), []).append(str(path))
    return groups


def default_rows(domain):
    """Use the same independent models as the in-session checks, not the public samples."""
    oracle = import_module(f"{__package__}.{domain}.oracle")
    if domain == "dsp":
        return list(oracle.vectors(*oracle.DEFAULT))
    if domain == "queue":
        return [json.loads(line) for line in oracle.vectors(8)]
    if domain == "layout":
        return [dict(inputs=pins, before=before, expect=after)
                for pins, before, after in oracle.reference(8)]
    return list(oracle.default_rows())


def default_hardware(exe, domain, task, source):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        spec = judge.inputs(domain, task, source, work, folder=project(domain))
        top = Path(spec["top"]).stem
        cmd = [exe, *design(spec, work)]
        signature = json.loads(run(work, *cmd, "--emit", "signature"))
        inputs, outputs = [{pin: port["width"] for pin, port in signature[side].items()}
                           for side in ("inputs", "outputs")]
        rows = default_rows(domain)
        (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
        (work / "rows.txt").write_text("".join("".join(pack(row["inputs"], inputs)) + "\n"
                                               for row in rows))
        # The interpreter also checks internal probes. Only top-level pins
        # survive synthesis. The first active edge initializes the registers.
        expected = [(i, phase, pack(row[field], outputs))
                    for i, row in enumerate(rows, 1)
                    for field, phase in (("before", "before"), ("expect", "after"))
                    if i > 1 or phase == "after"]
        costs = {}
        for fmt in FORMATS:
            costs[fmt], files = gate_cost(work, cmd, top, fmt, inputs, outputs)
            for file in files:
                trace = simulate(work, file, top)
                require(len(trace) == len(expected), (top, fmt, file, len(trace), len(expected)))
                for (i, phase, values), line in zip(expected, trace, strict=True):
                    for pin, want, got in zip(outputs, values, line.split(), strict=True):
                        require(want == got, (top, fmt, file, i, phase, pin, want, got))
        return dict(samples=len(rows), observations=len(expected), costs=costs)


def verify(exe, answers, item):
    (domain, task, _), ids = item
    source = answers / ids[0]
    # Stage 165 has dedicated testbenches for every configuration, including
    # dual-clock designs. The four additional tasks use a single-clock bench.
    original = domain in DOMAINS
    result = score(exe, domain, task, source, orc=True, hardware=original)
    require(result["ok"], (ids, result.get("error")))
    report = dict(domain=domain, task=task, ids=ids, checks=result["checks"])
    if not original:
        report["default_hardware"] = default_hardware(exe, domain, task, source)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--followup", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    with archived(HERE / ("followup" if args.followup else "answers")) as answers:
        groups = passing_designs(answers)
        require(groups, "no independently accepted submissions")
        # Some project testbenches already run the four formats concurrently.
        with ThreadPoolExecutor(4) as workers:
            reports = workers.map(lambda item: verify(exe, answers, item), groups.items())
            text = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in reports)
    args.report.write_text(text)
    print(f"{sum(map(len, groups.values()))} accepted submissions, {len(groups)} distinct designs")


if __name__ == "__main__":
    main()

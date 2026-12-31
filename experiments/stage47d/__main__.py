"""Exercise the public CLI with real stimuli and independent event/transaction models."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.contracts.replay import digest, file_digest, read_capture
from ..stage5.runner import edit
from ..stage8c import Design
from ..stage8c.oracle import workload
from ..stage41bind import require
from ..stage41bind.project import fault_targets, generate
from ..stage41bind.traffic import BURST, reference

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIELD = ["--field", "data_out"]
ORDER = ["--order", "valid_in", "ready_in", "data_in", "data_out"]
CHECKS = ["--field", "y", "--field", "seq_out", "--clear", "rst",
          "--order", "valid_in", "ready_in", "seq_in", "seq_out"]
CODES = dict(sampled=0, failed=1, uncovered=3, incomplete=3, unknown=5, error=2)


def write(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


class Driver:
    def __init__(self, work, compiler):
        self.work, self.compiler = work, compiler
        self.cases = {}
        self.refusals = {}

    def call(self, args, want):
        command = [sys.executable, "-m", "xumi_tools.contracts", "--compiler", self.compiler, *args]
        result = subprocess.run(command, cwd=self.work, text=True, capture_output=True,
                                env=dict(os.environ, PYTHONPATH=str(ROOT)), timeout=60)
        require(result.returncode == CODES[want] and not result.stderr,
                f"{args}: {result.returncode}: {result.stderr} {result.stdout[:1000]}")
        report = json.loads(result.stdout)
        require(report["status"] == want, report)
        return report

    def reject(self, key, args, detail):
        error = self.call(args, "error")["error"]
        require(detail in error, error)
        self.refusals[key] = detail

    def check(self, name, sources, flags, timeline, want, first=None):
        prefix = name + ".prefix"
        result = self.call([*sources, *flags, *timeline, "--capture", prefix], want)
        require(result["kind"] == "finite_trace" and result["engine"] == "interpreter", result)
        if first:
            observed = result["first"]
            actual = tuple(observed[key] for key in ("index", "phase", "rule", "field", "expected", "actual"))
            require(first == actual, f"{name}: expected {first}, observed {actual}")
            saved = read_capture(self.work / prefix)
            require(len(saved["requests"]) == len(saved["trace"]) == observed["row"], name)
            again = self.call([*sources, "--replay", prefix], want)
            require(again["reproduced"] and again["first"] == observed and
                    again["prefix_sha256"] == result["prefix_sha256"], "prefix changed")
            result["replayed_rows"] = again["simulated"]
        else:
            require(result["first"] is None and not (self.work / prefix).exists(), name)
        self.cases[name] = result
        return result


def pipeline(driver, depth):
    folder = f"pipe{depth}"
    path = driver.work / folder
    generate(path, depth)
    events, transactions, stats = reference(depth)
    source = [folder+"/FixedPipe.xum", "--lib", folder+"/mul/Mul8.xum", "-P", f"STAGES={depth}"]
    timeline = ["--events", folder+"/events.jsonl"]
    result = driver.check(folder, source, CHECKS, timeline, "sampled")
    require(result["bound"] == dict(edges=len(events)//2, rows=len(events)), result)
    counts = result["counts"]
    for key, expected in (("accepted", "accepted"), ("delivered", "delivered"),
                          ("cancelled_ids", "cancelled"), ("hold", "output_blocked")):
        require(counts[key] == stats[expected], f"{folder} {key} {counts}")
    require(counts["cancel"] == len({t["reset"] for t in transactions if "reset" in t}), counts)
    empty = events[:2*(1+len(BURST)+4)]
    write(path/"empty.jsonl", empty)
    driver.check(folder+"_empty", source, CHECKS, ["--events", folder+"/empty.jsonl"], "uncovered")

    top, mul = path/"FixedPipe.xum", path/"mul/Mul8.xum"
    faults = {
        "internal": ((top, "move1 ? total : wide", "total") if depth == 3 else
                     (mul, "advance ? total : saved", "total")),
        "reset": (top, "next full3 = rst ? 0", "next full3 = rst ? (ready_out ? 0 : full3)"),
        "tag": (top, "move3 ? tag2", "move3 ? tag1"),
        "payload": (top, "move3 ? bounded : limited", "move3 ? bounded : limited ^ 1"),
    }
    for name, (file, old, new) in faults.items():
        original = file.read_text()
        file.write_text(edit(original, old, new))
        if name == "payload":
            n, before = next((i+2, events[i]["expect"]["y"]) for i in range(2, len(events), 2)
                             if events[i]["expect"]["valid_out"] and not events[i]["inputs"]["rst"]
                             and not events[i]["inputs"]["ready_out"])
            rule, field, after = "hold", "y", before ^ 1
        else:
            n, field, before, after = fault_targets(depth)["hold" if name == "internal" else name]
            rule = dict(internal="reference", reset="cancel", tag="order")[name]
        key = folder+"_"+name
        # Include a suffix past the predicted error. Replay must stop at the first bad observation.
        write(path/"bad.jsonl", events[:n+8])
        driver.check(key, source, CHECKS, ["--events", folder+"/bad.jsonl"], "failed",
                     (n, "after", rule, field, before, after))
        if name == "tag" and depth == 3:
            saved = mul.read_text()
            mul.write_text(saved+"\n")
            driver.reject("changed_child", [*source, "--replay", key+".prefix"], "stale snapshot: sources")
            mul.write_text(saved)
        file.write_text(original)


def elastic(driver):
    src = driver.work / "Elastic.xum"
    original = (ROOT / "examples/elastic/next.xum").read_text()
    src.write_text(original)
    rows = list(map(json.loads, (HERE/"elastic.jsonl").read_text().splitlines()))
    source = [src.name]
    timeline = ["--sim", "short.jsonl"]
    for name, instructions, want, missing in (
        ("complete", rows, "sampled", []),
        ("empty", rows[:2]+rows[-1:], "uncovered", ["hold", "cancel"]),
        ("no_reset", rows[:4]+rows[-1:], "uncovered", ["cancel"]),
        ("no_wait", rows[:2]+rows[5:6], "uncovered", ["hold"]),
        ("cut", rows[:3], "incomplete", ["cancel"]),
    ):
        write(driver.work / timeline[-1], instructions)
        result = driver.check(name, source, FIELD+ORDER, timeline, want)
        require(result["missing"] == missing, result)
    write(driver.work / timeline[-1], rows)
    for key, old, new, fault in (
        ("drop", "valid_in : full", "valid_in : 0", (3, "after", "hold", "valid_out", 1, 0)),
        ("replace", "(ready & valid_in)", "valid_in", (3, "after", "hold", "data_out", 17, 22)),
        ("leak", "drive valid_out = full", "drive valid_out = full | (ready_out & (data_in == 63))",
         (6, "after", "cancel", "valid_out", 0, 1)),
    ):
        src.write_text(edit(original, old, new))
        driver.check(key, source, FIELD+ORDER, timeline, "failed", fault)
    args = [*source, "--replay", "leak.prefix"]
    driver.reject("params", [*args, "-P", "W=8"], "stale snapshot: arguments")
    driver.reject("overwrite", [*source, *FIELD, *timeline, "--capture", "leak.prefix"], "File exists")
    write(driver.work / timeline[-1], rows[:-1])
    driver.reject("stimulus", [*args, *timeline], "stale stimulus")
    path = driver.work / "leak.prefix"
    stale = json.loads(path.read_text())
    stale["prefix"]["result"]["first"]["index"] += 1
    path.write_text(json.dumps(stale))
    driver.reject("prefix", args, "invalid prefix")
    stale["sha256"] = digest(stale["prefix"])
    path.write_text(json.dumps(stale))
    driver.reject("changed_witness", args, "did not reproduce")
    for key in ("compiler", "checker"):
        stale["prefix"]["revision"][key] = "0"*64
        stale["sha256"] = digest(stale["prefix"])
        path.write_text(json.dumps(stale))
        driver.reject(key, args, f"stale snapshot: {key}")
        stale["prefix"]["revision"][key] = driver.cases["leak"]["revision"][key]
    src.write_text(original)
    driver.reject("source", [*source, "--replay", "drop.prefix"], "stale snapshot: sources")


def crossing(driver):
    relay = Design("Relay", 8, 4)
    samples, summary = workload(relay, quick=True)
    sources = []
    for path in relay.sources:
        shutil.copyfile(path, driver.work / path.name)
        if sources:
            sources.append("--lib")
        sources.append(path.name)
    rows = [dict(inputs=p, expect=a) for p, a in samples]
    write(driver.work / "relay.jsonl", rows)
    timeline = ["--events", "relay.jsonl"]
    result = driver.check("relay", sources, FIELD, timeline, "sampled")
    totals = summary["totals"]
    require(result["counts"]["hold"] == totals["blocked_output"]
            and result["counts"]["delivered"] == totals["delivered"], result)
    require(result["binding"]["edge"] == "falling" and result["binding"]["clock"] == "clk_dst",
            result["binding"])
    driver.reject("foreign_field", [*sources, *timeline, "--field", "offered"], "domain egress")
    i = next(i for i in range(1, len(rows)) if rows[i-1]["inputs"]["clk_dst"] and
             not rows[i]["inputs"]["clk_dst"] and rows[i]["inputs"]["rst_n"])
    rows[i]["inputs"]["ready_out"] ^= 1
    write(driver.work / "relay.jsonl", rows)
    driver.reject("missing_setup", [*sources, *FIELD, *timeline], "stable non-clock pins")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/p43/default/release/xumi"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    start = file_digest(compiler)
    with TemporaryDirectory(prefix="xumi-stream-") as tmp:
        work = Path(tmp)
        driver = Driver(work, compiler)
        elastic(driver)
        for depth in (3, 4):
            pipeline(driver, depth)
        crossing(driver)
        for name in ("UnknownRead.xum", "partial.jsonl"):
            shutil.copyfile(HERE / name, work / name)
        result = driver.check("unknown", ["UnknownRead.xum"], FIELD, ["--events", "partial.jsonl"],
                              "unknown", (6, "after", "unknown", "data_out", "known", None))
        require(result["first"]["bits"] == dict(value=15, known=15), result)
        require(file_digest(compiler) == start, "compiler changed")
        report = json.dumps(dict(cases=driver.cases, refusals=driver.refusals), indent=2, sort_keys=True)
    if args.json:
        args.json.write_text(report+"\n")
    else:
        print(report)


if __name__ == "__main__":
    main()

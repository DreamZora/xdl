"""Check public localization and lossless hardware diffs against frozen inputs."""
import argparse
import csv
import json
from pathlib import Path
import shutil
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from experiments.r6b.local.check import prepare
from experiments.r6b.local.faults import FAULTS
from experiments.r6b.traps.check import FIRST, SOURCES, plan, reference
from experiments.stage78lang import require
from experiments.stage153.control import oracle

# These replacements in traps.check.faults are local to its original runner.
CORE, CSR = "PipeCore32.xum", "IrqCsr.xum"
TRAPS = {
    "no_prefetch_irq": (CORE, "boundary = fresh | arbitrate", "boundary = fresh"),
    "consume_old_error": (CORE, "let discard = killed | (arbitrate & csr.interrupt)",
                          "let discard = killed"),
    "wrong_vector": (CORE, "drain ? (csr.interrupt ? csr.mtvec : ip)", "drain ? ip"),
    "wrong_priority": (CSR, "2147483659", "2147483651"),
    "no_return_enable": (CSR, "(commit & returning) ? mpie", "(commit & returning) ? 0"),
    "save_offered": (CORE, "trap_pc = ip", "trap_pc = held ? offered_pc : ip"),
    "withdraw_on_stall": (CORE, "(fresh & !csr.interrupt) | held",
                          "(fresh | held) & !csr.interrupt"),
    "misreport_store": (CORE, "store ? 7 : 5", "store ? 5 : 5"),
    "ignore_alignment": (CORE, "memory & !lane.aligned", "store & !lane.aligned"),
}


def run(work, *args, status=0):
    p = subprocess.run(args, cwd=work, capture_output=True, timeout=30)
    require(p.returncode == status, (args, p.returncode, p.stdout[:400], p.stderr[:400]))
    return p


def faults():
    irq = plan()
    require(reference(irq)["samples"] == 700 and TRAPS.keys() == FIRST.keys(), "trap input")
    local, _ = prepare()
    require(len(local) == 321 and len(FAULTS) == 11, "local input")
    yield irq.rows, {k: (*v, FIRST[k]) for k, v in TRAPS.items()}
    yield local, FAULTS


def compact_context(work, cmd, row, expr):
    raw = run(work, *cmd, "--compact").stdout
    (work/"base.json").write_bytes(raw)
    more = run(work, *cmd, "--compact", "--baseline", "base.json",
               "--limit", "512", "--history", "4").stdout
    base, expanded = map(json.loads, (raw, more))
    require(base["snapshot"] == expanded["snapshot"], row["fault"])
    sources = {f.name: f.read_text().splitlines() for f in work.glob("*.xum")}
    expected = dict(test="trap", kind="sample", index=row["sample"], phase=row["phase"],
                    signal=row["signal"], expected=row["expected"], actual=row["actual"],
                    bits=hex(row["expected"] ^ row["actual"]))

    def read(report):
        ctx = report["review"]["context"]
        require(expected.items() <= ctx["first"].items(), (row["fault"], ctx["first"], expected))
        root = f"PipeCore32.{row['signal']}"
        require(ctx["roots"] == [root] and ctx["signals"][root]["role"] == "output", root)
        history = ctx["history"]
        require(history["scope"] == "static_candidates" and
                history["rows"][0][:4] == [root, row["sample"], row["phase"], expected["bits"]],
                (row["fault"], history["rows"][0]))
        lines = {}
        for file, numbered in ctx["lines"].items():
            for i, text in numbered:
                require(i > 0 and text == sources[file][i-1] and (file, i) not in lines,
                        (row["fault"], file, i, text))
                lines[file, i] = text
        require(ctx["source_bytes"] == sum(len(t.encode()) for t in lines.values()), row["fault"])
        return lines

    first, extra = read(base), read(expanded)
    require(base["review"]["context"]["truncated"] and
            not expanded["review"]["context"]["truncated"], row["fault"])
    site = row["file"], row["line"]
    require(expr in extra.get(site, ""), ("not found after expanding", row["fault"]))
    repeated = first.keys() & extra.keys()
    row.update(first_hit=int(expr in first.get(site, "")), first_bytes=len(raw), more_bytes=len(more),
               first_lines=len(first), new_lines=len(extra)-len(repeated), repeated_lines=len(repeated),
               repeated_source_bytes=sum(len(first[k].encode()) for k in repeated))


def pipeline(work, exe, compact):
    files = {f.name: f.read_text() for f in map(Path, SOURCES)}
    args = [CORE]
    for f in files:
        if f != CORE:
            args.extend(["--lib", f])
    (work/"plan.json").write_text('{"tests":[{"name":"trap","sim":"replay.jsonl"}]}')
    for rows, replacements in faults():
        with (work/"replay.jsonl").open("w") as stream:
            for i, (pins, post, pre) in enumerate(rows):
                row = dict(inputs=pins, expect=post)
                if i:
                    row["before"] = pre
                print(json.dumps(row, separators=(",", ":")), file=stream)
        for name, (file, old, new, event) in replacements.items():
            require(files[file].count(old) == 1, name)
            for f, src in files.items():
                (work/f).write_text(src.replace(old, new) if f == file else src)
            line = files[file].split(old)[0].count("\n") + 1
            sample, phase, signal, want, got = event
            failure = run(work, exe, *args, "--sim", "replay.jsonl", status=1)
            expected = f"sample {sample} phase={phase} signal={signal} expected={want} actual={got}"
            require(expected in failure.stderr.decode(), (name, failure.stderr))
            cmd = [exe, "assist", *args, "--review", "plan.json"]
            raw = run(work, *cmd, "--path", signal, "--limit", "64").stdout
            ctx = json.loads(raw)["review"]["context"]
            lines = {(v["file"], v["line"]): v["text"] for v in ctx["lines"]}
            row = dict(fault=name, file=file, line=line, sample=sample, phase=phase,
                       signal=signal, expected=want, actual=got, plain_bytes=len(raw),
                       plain_hit=int(new in lines.get((file, line), "")))
            if compact:
                compact_context(work, cmd, row, new)
                (work/"good.xum").write_text(files[file])
                fixed = run(work, *cmd, "--compact", "--limit", "1", "--baseline", "base.json",
                            "--replace", f"{file}=good.xum", "--full")
                report = json.loads(fixed.stdout)["review"]
                require(report["status"] == "checked" and report["tests"]["trap"]["checked"] == len(rows),
                        ("repair failed", name))
            yield row


def control(work, exe, reset, compact):
    for f in Path("experiments/stage153/control").glob("*.xum"):
        shutil.copy(f, work)
    (work/"stress.jsonl").write_text(oracle.text(oracle.oracle(98)[0]))
    tests = [dict(name=p, sim="stress.jsonl", outputs=[p])
             for p in ("value", "owner", "ack", "fault")]
    (work/"plan.json").write_text(json.dumps(dict(tests=tests)))
    cmd = [exe, "assist", "control.xum", "--lib", "head_counter.xum", "--lib", "bucket.xum",
           "--lib", "grant.xum", "-P", "N=98", "--review", "plan.json", "--path", "value"]
    bucket = work/"bucket.xum"
    original = bucket.read_text()
    edits = ["--baseline", "base.json", "--replace", "bucket.xum=wrong.xum"]
    if reset:
        # All counters have identical arithmetic and source coordinates. Only
        # the reset of the first counter changes, by one bit.
        original = original.replace("module bucket(", "module bucket[K: pos = 1, const INIT = K - 1](")
        bucket.write_text(original.replace("uint[4] = 0", "uint[4] = INIT"))
        head = (work/"head_counter.xum").read_text()
        (work/"special.xum").write_text(head.replace("bucket(", "bucket[K = 2]("))
        edits.extend(["--replace", "head_counter.xum=special.xum"])
    (work/"wrong.xum").write_text(bucket.read_text().replace("count +% step_in", "count -% step_in"))
    (work/"base.json").write_bytes(run(work, *cmd).stdout)
    ordinary = run(work, *cmd, *edits, status=1).stdout
    review = json.loads(ordinary)["review"]
    expected = (4, "before", 0, 1) if reset else (5, "after", 9, 7)
    event = review["tests"]["value"]["diagnostic"]["event"]
    require(event["signal"] == "value" and
            (event["index"], event["phase"], event["expected"], event["actual"]) == expected, event)
    changes = review["diff"]["changes"]
    regs = [item for item in changes if item["kind"] == "register"]
    expected_paths = {"control.first.count.count"} | {f"control.rest$gen${i}.count" for i in range(97)}
    require(len(regs) == 98 and {r["path"] for r in regs} == expected_paths, "counter inventory")
    for r in regs:
        bit = int(reset and r["path"] == "control.first.count.count")
        require(r["new"]["reset"] == f"{bit}:Uint(4)", r)
    size = len(json.dumps(changes, separators=(",", ":")).encode())
    print("special reset:", reset, "changes:", len(changes), "bytes:", size)
    if compact:
        raw = run(work, *cmd, *edits, "--compact", "--limit", "1", status=1).stdout
        brief = json.loads(raw)["review"]
        for field in ("status", "selection", "impacted_outputs", "wiring", "budget", "tests"):
            require(brief[field] == review[field], ("changed validation", field))
        groups = brief["diff"]["changes"]
        require(len(groups) == (3 if reset else 1), ("group count", len(groups)))
        folded_size = len(json.dumps(groups, separators=(",", ":")).encode())
        expanded = []
        for g in groups:
            paths = g.pop("paths")
            expanded.extend(dict(g, path=p) for p in paths)
        require(changes == expanded, "lost change details or instance order")
        print("groups:", len(groups), "bytes:", folded_size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--plain", action="store_true", help="only run the stage 156 baseline")
    options = parser.parse_args()
    exe = options.xumi.resolve()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        rows = list(pipeline(work, exe, not options.plain))
        for reset in (False, True):
            control(work, exe, reset, not options.plain)
    misses = [r["fault"] for r in rows if not r["plain_hit"]]
    print("64 signals:", median(r["plain_bytes"] for r in rows), "B; missing:", misses)
    require(misses == ["miss_x5", "drop_successor"], "unexpected baseline")
    if not options.plain:
        misses = [r["fault"] for r in rows if not r["first_hit"]]
        require(len(misses) <= 2, ("missed more locations", misses))
        require(all(r["first_bytes"] < r["plain_bytes"] for r in rows), "larger initial response")
        print("compact missing:", misses, "after expanding: []")
        for key in ("first_bytes", "more_bytes", "new_lines", "repeated_lines", "repeated_source_bytes"):
            print(key, "median:", median(r[key] for r in rows), "total:", sum(r[key] for r in rows))
    if options.csv:
        with options.csv.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()

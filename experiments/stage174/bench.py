"""Paired project receipts and resident draft checks on one Linux runner."""
import argparse
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from itertools import permutations
import json
from math import ceil, sqrt
import os
from pathlib import Path
import platform
from select import select
from shutil import copy
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import tomllib

from ..evidence_output import new_report, save_report
from ..rtl_map.audit import require
from ..rtl_map.bench import child_ns, process_cpu

PROJECT = ("project", "examples/r8/system.toml", "--events")
REVIEW = ("assist", "sampler.xum", "--review", "review.json", "--compact")
ORDERS = list(permutations("abr"))
ROUNDS = 12
EDITS = 101
EVENTS = 12485
TAIL = 11386
STEPS = 2048


def sampler(expr):
    return f"""module sampler(in clk: clock, in rst: bit, in take: bit, in din: uint[16], out q: uint[16]) {{
    sync rising(clk) reset high(rst) {{
        reg saved: uint[16] = 0
        next saved = {expr}
        drive q = saved
    }}
}}
"""


def prepare(root, bins):
    # Keep the two compilers on the *same* inputs, including the relative
    # paths in the manifest. Never change the checked-in boot trace.
    base = Path(__file__).resolve().parents[2] / PROJECT[1]
    manifest = tomllib.loads(base.read_text())
    work = (root / PROJECT[1]).parent
    for name in [base.name, manifest["source"], *manifest["libs"], *manifest["images"].values(),
                 *manifest["timing"], *manifest["tests"].values()]:
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        copy(base.parent / name, work / name)
    boot = work / manifest["tests"]["boot"]
    outputs = [dict(event=i, after=json.loads(line)["expect"])
               for i, line in enumerate(boot.read_bytes().splitlines(), 1)]
    require(len(outputs) == EVENTS and all(len(row["after"]) == 6 for row in outputs), "R8 scope")
    require(outputs[9577]["after"]["done"] == 1 and outputs[TAIL-1]["after"]["uart_tx"] == 0,
            "expected the third UART frame after done")
    end = dict(status="ok", engine="interpreter", events=EVENTS, checked=EVENTS)
    # This is the public project trace checksum, including its final count
    # object and LF. Its oracle uses the original expected pin values.
    canonical = json.dumps([*outputs, end], sort_keys=True, indent=2).encode() + b"\n"
    trace = dict(end, sha256=sha256(canonical).hexdigest())

    expected = b"".join(json.dumps(row, sort_keys=True, separators=(",", ":")).encode() + b"\n"
                        for row in [*outputs, end])
    args = [manifest["source"], "--events", boot.name]
    for item in manifest["libs"]:
        args.extend(["--lib", item])
    for name, path in manifest["images"].items():
        args.extend(["--image", f"{name}={path}"])
    for item in manifest["timing"]:
        args.extend(["--timing", item])
    for arm in ("a", "b"):
        raw, _ = once(work, bins[arm], args)
        require(raw == expected, (arm, "raw R8 JSONL differed from expected pins"))

    (root / "sampler.xum").write_text(sampler("take ? din : (saved +% 0)"))
    (root / "review.json").write_text(json.dumps({"tests": [{"name": "hold", "sim": "test.jsonl"}]}))
    saved = 0
    with (root / "test.jsonl").open("w") as vectors:
        for i in range(1, STEPS + 1):
            pins = dict(rst=int(i == 1), take=int(i != STEPS), din=i)
            before = saved
            if not pins["rst"] and pins["take"]:
                saved = pins["din"]
            row = dict(inputs=pins)
            if i % 2 == 0:
                row.update(before=dict(q=before), expect=dict(q=saved))
            print(json.dumps(row), file=vectors)
    return boot, trace, len(expected)


def once(root, exe, args, peak=False):
    rss = root / "rss"
    cmd = [exe, *args]
    if peak:
        cmd = ["/usr/bin/time", "-o", rss, "-f", "%M", *cmd]
    cpu = child_ns()
    start = perf_counter_ns()
    proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=60)
    stats = dict(wall=perf_counter_ns() - start, cpu=child_ns() - cpu)
    require(proc.returncode == 0 and not proc.stderr, (args, proc.stderr[:400], proc.stdout[:400]))
    return proc.stdout, (dict(peak_kib=int(rss.read_text())) if peak else stats)


def preflight(root, bins, boot, trace):
    expected, identities = {}, {}
    # Exactly two identity-dependent fields per command may differ across
    # versions. Save them, then require each arm's full original bytes.
    for arm, exe in bins.items():
        full, _ = once(root, exe, PROJECT)
        review, _ = once(root, exe, REVIEW)
        expected[arm] = {"project": full, "review": review}
        report, reply = json.loads(full), json.loads(review)
        unit = report["units"]["@root"]
        require(report["status"] == "passed" and unit["state"] == "rebuilt"
                and unit["top"] == "R8Top" and unit["traces"] == {"boot": trace}
                and set(unit["sha256"]) == {"ir", "signature", "sv", "v", "timing"}, unit["traces"])
        require(reply["review"]["status"] == "context" and reply["review"]["context"]["first"] is None
                and "blocked" not in reply["review"]["context"], reply)
        compiler = report.pop("compiler_sha256")
        require(reply.pop("compiler") == compiler, "project and review used different builds")
        identities[arm] = dict(compiler=compiler, unit_key=unit.pop("key"), snapshot=reply.pop("snapshot"))
        normalized = json.dumps([report, reply], sort_keys=True)
        if arm == "a":
            reference = normalized
        require(reference == normalized, (arm, "CLI content mismatch"))
    require(identities["a"] == identities["r"], "baseline copies disagree")
    for key in identities["a"]:
        require(identities["a"][key] != identities["b"][key], (key, "stale identity"))

    summary, _ = once(root, bins["b"], [*PROJECT, "--summary"])
    brief = json.loads(summary)
    require(len(summary) <= 1024 and brief["status"] == "passed" and brief["engine"] == "interpreter"
            and brief["top"] == "R8Top" and brief["tests"] == 1
            and brief["events"] == brief["checked"] == EVENTS and brief["after_values"] == EVENTS * 6,
            brief)
    expected["b"]["summary"] = summary

    original = boot.read_bytes()
    lines = original.splitlines(keepends=True)
    bad = json.loads(lines[TAIL-1])
    bad["expect"]["uart_tx"] = 1
    lines[TAIL-1] = json.dumps(bad).encode() + b"\n"
    lines.insert(TAIL, b"invalid\n")
    boot.write_bytes(b"".join(lines))
    for arm, mode in [("a", "project"), ("b", "project"), ("b", "summary")]:
        opts = ["--summary"] if mode == "summary" else []
        proc = subprocess.run([bins[arm], *PROJECT, *opts], cwd=root, capture_output=True, timeout=60)
        require(proc.returncode == 1 and not proc.stdout, (arm, mode, proc.stderr[:400]))
        error = json.loads(proc.stderr)
        event = error["diagnostic"]["event"]
        require(error["code"] == "E_MISMATCH" and error["diagnostic"]["secondary"]["line"] == TAIL
                and event["index"] == TAIL and event["signal"] == "uart_tx" and event["phase"] == "after"
                and event["expected"] == 1 and event["actual"] == 0, error)
        if arm == "a":
            original_error = error
        require(error == original_error, (arm, mode, "different first error", error))
    boot.write_bytes(original)
    # Every measured project invocation below must reproduce the pre-fault receipt.
    return expected, identities, dict(trace=trace, summary=brief, failure=original_error,
                                      artifacts=unit["sha256"])


def requests(root, snapshot):
    review = dict(plan="review.json", compact=True)
    req = dict(version=1, top="sampler.xum", review=review)

    def encode(row):
        return json.dumps(row, separators=(",", ":")).encode() + b"\n"

    data = {"first": encode(req)}
    review.update(baseline=snapshot, full=True)
    for phase, expr in [("edit", "take ? din : saved"), ("alternate", "!take ? saved : din"),
                        ("fault", "take ? din : (saved +% 1)")]:
        data[phase] = encode(dict(req, overlays={str(root / "sampler.xum"): sampler(expr)}))
    return data


@contextmanager
def server(root, exe, status):
    proc = subprocess.Popen([exe, "--session-v1"], cwd=root, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        yield proc
        extra, err = proc.communicate(timeout=15)
        require(proc.returncode == status and not extra and not err, (proc.returncode, extra, err))
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def exchange(proc, data):
    cpu = process_cpu(proc.pid)
    start = perf_counter_ns()
    proc.stdin.write(data)
    proc.stdin.flush()
    require(select([proc.stdout], [], [], 60)[0], "V1 response timeout")
    raw = proc.stdout.readline()
    end = perf_counter_ns()
    elapsed = process_cpu(proc.pid) - cpu
    require(raw.endswith(b"\n"), "incomplete V1 reply")
    lines = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
    peak = next(int(line.split()[1]) for line in lines if line.startswith("VmHWM:"))
    return raw, end, dict(wall=end-start, cpu=elapsed, peak_kib=peak)


def checked(raw, identity, phase):
    reply = json.loads(raw)
    require(reply.pop("compiler") == identity["compiler"]
            and reply.pop("snapshot") == identity["snapshot"], (phase, "stale V1 identity"))
    review = reply["review"]
    require(reply["version"] == 1 and reply["ok"] == (phase != "fault"), reply)
    if phase == "first":
        require(review["status"] == "context" and review["context"]["first"] is None
                and "blocked" not in review["context"] and not reply["reuse"]["compiler"], reply)
    else:
        require(reply["reuse"]["compiler"] and review["selection"]["selected"] == ["hold"]
                and review["diff"]["new"]["metrics"]["register_bits"] == 16, review)
        test = review["tests"]["hold"]
        if phase == "fault":
            first = test["diagnostic"]["event"]
            require(review["status"] == "rejected" and test["diagnostic"]["code"] == "E_MISMATCH"
                    and first["phase"] == "after" and first["index"] == STEPS and first["signal"] == "q"
                    and first["expected"] == STEPS-1 and first["actual"] == STEPS, review)
        else:
            require(review["status"] == "checked" and test["status"] == "passed"
                    and test["samples"] == STEPS and test["checked"] == STEPS//2, review)
    return json.dumps(reply, sort_keys=True)


def measure(root, bins, expected, identities, window, cpu):
    jobs = {arm: requests(root, info["snapshot"]) for arm, info in identities.items()}

    def order(i):
        return ORDERS[(window + i - 1) % len(ORDERS)]

    rows = []

    def record(i, step, arm, data, reply, phase):
        rows.append(dict(window=window, cpu_id=cpu, round=i, arm=arm,
                         pos=order(i).index(arm) if step != "summary" else 0,
                         step=step, phase=phase, output_bytes=len(reply), **data))

    def session(steps, exit_code):
        with ExitStack() as stack:
            procs = {}
            for i, step, phase in steps:
                replies = {}
                for arm in order(i):
                    if phase == "first":
                        start = perf_counter_ns()
                        procs[arm] = stack.enter_context(server(root, bins[arm], exit_code))
                    raw, end, data = exchange(procs[arm], jobs[arm][phase])
                    if phase == "first":
                        data["start_to_reply"] = end - start
                    replies[arm] = checked(raw, identities[arm], phase)
                    if step != "warmup":
                        record(i, step, arm, data, raw, phase)
                require(replies["a"] == replies["b"] == replies["r"], (step, i, "V1 mismatch"))

    for i in range(1, ROUNDS + 1):
        for mode, args in [("project", PROJECT), ("review", REVIEW), ("summary", (*PROJECT, "--summary"))]:
            arms = order(i) if mode != "summary" else ("b",)
            for arm in arms:
                reply, data = once(root, bins[arm], args)
                require(reply == expected[arm][mode], (i, mode, arm))
                peak_reply, peak = once(root, bins[arm], args, peak=True)
                require(peak_reply == reply, (i, mode, arm, "memory sample"))
                data.update(peak)
                record(i, mode, arm, data, reply, mode)
        # A V1 process that encountered a failed draft exits 1 even after a repair.
        session([(i, "first", "first"), (i, "fault", "fault"), (i, "repair", "edit")], 1)

    warm = [(1, "warmup", "first"), (1, "warmup", "alternate")]
    edits = [(i, "hot", "edit" if i % 2 else "alternate") for i in range(1, EDITS + 1)]
    session(warm + edits, 0)
    return rows


def summarize(rows):
    groups = defaultdict(dict)
    for row in rows:
        for metric in ("wall", "cpu", "start_to_reply", "peak_kib"):
            if metric in row:
                key = (row["window"], row["step"], metric)
                groups[key].setdefault(row["round"], {})[row["arm"]] = row[metric]
    result = []
    for (window, step, metric), group in groups.items():
        arms = "b" if step == "summary" else "abr"
        n = EDITS if step == "hot" else ROUNDS
        require(sorted(group) == list(range(1, n+1)) and
                all(set(r) == set(arms) for r in group.values()), (window, step, metric, "incomplete"))
        units = "KiB" if metric == "peak_kib" else "ms"
        scale = 1 if units == "KiB" else 1e6
        series = {arm: sorted(r[arm] / scale for r in group.values()) for arm in arms}
        item = dict(window=window, step=step, metric=metric, units=units, n=n,
                    medians={arm: median(values) for arm, values in series.items()},
                    p95={arm: values[ceil(.95*n)-1] for arm, values in series.items()},
                    maxima={arm: values[-1] for arm, values in series.items()})
        if arms == "abr":
            require(all(min(r.values()) > 0 for r in group.values()), (window, step, metric, "zero reading"))
            item["change"] = median(r["b"] / sqrt(r["a"]*r["r"]) for r in group.values()) - 1
            item["noise"] = median(max(r["a"]/r["r"], r["r"]/r["a"]) for r in group.values()) - 1
        result.append(item)
        if metric in {"wall", "peak_kib"}:
            print(json.dumps(item), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--base-rev", required=True)
    parser.add_argument("--candidate-rev", required=True)
    parser.add_argument("--out", required=True, type=new_report)
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) >= 2, "two available CPUs required")
    rows = []
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        bins = {arm: copy(exe, root / arm) for arm, exe in
                (("a", args.baseline), ("b", args.candidate), ("r", args.baseline))}
        versions = {arm: subprocess.check_output([exe, "--version"], text=True).strip()
                    for arm, exe in bins.items()}
        boot, trace, raw_bytes = prepare(root, bins)
        expected, identities, checks = preflight(root, bins, boot, trace)
        checks["r8_raw_bytes"] = raw_bytes
        checks["r8_summary_bytes"] = len(expected["b"]["summary"])
        for window, cpu in enumerate((cpus[0], cpus[-1])):
            os.sched_setaffinity(0, {cpu})
            rows.extend(measure(root, bins, expected, identities, window, cpu))
    rustc = subprocess.check_output(["rustc", "--version"], text=True).strip()
    report = dict(baseline=args.base_rev, candidate=args.candidate_rev, versions=versions,
                  identities=identities, checks=checks, uname=list(platform.uname()),
                  python=platform.python_version(), rustc=rustc,
                  raw_units="ns; peak_kib in KiB", summary=summarize(rows), rows=rows)
    save_report(args.out, json.dumps(report, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()

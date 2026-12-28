"""Paired, identical-input replays and delivery checks on the public CLI."""
from hashlib import sha256
import json
import os
from tempfile import TemporaryDirectory
from pathlib import Path
import subprocess

from ..orc.measure import encoded
from ..stage7d.edits import launch
from ..stage7d.measure import digest, run, verify
from ..stage7d.orc_feedback import exchange, stop
from ..stage74probe.verify import inputs, timings

FILES = ("sv", "v", "map", "rtlil", "gates", "netmap")
TOOLS = (*FILES, "dual", "four", "cli", "session", "probe")


def expect(lines, events):
    """Translate oracle records to complete CLI bytes, including final counts."""
    unit = "event" if events else "sample"
    out = bytearray()
    n = 0
    for n, line in enumerate(lines, 1):
        row = json.loads(line)
        expected = {unit: n, "after": row["expect"]}
        if not events:
            expected["before"] = row.get("before")
        out.extend(encoded(expected))
    if not n:
        raise ValueError("empty trace")
    out.extend(encoded(dict(engine="interpreter", status="ok", checked=n, **{unit+"s": n})))
    return bytes(out)


def sources(case):
    def record(s):
        path = Path(s)
        return [path.name, digest(path)]

    return dict(sources=[record(p) for p in [case["top"], *case["libs"]]],
                images={k: record(v) for k, v in case["images"].items()},
                events=case["events"], params=case["params"])


def fixtures(work, compiler):
    for name, case, cmd in inputs(work, compiler):
        (work / "case.json").write_text(json.dumps(case))
        stimulus = work / "checked.jsonl"
        lines = stimulus.read_bytes().splitlines(keepends=True)
        (work / "one.jsonl").write_bytes(lines[0])
        wanted = expect(lines, case["events"])
        identity = sources(case)
        meta = dict(**identity, rows=len(lines), checked=digest(stimulus),
                    trace=sha256(wanted).hexdigest(), bytes=len(wanted))
        yield name, case, cmd[1:], meta, wanted, expect(lines[:1], case["events"])
        if digest(stimulus) != meta["checked"] or sources(case) != identity:
            raise ValueError("workload changed")


def fault(work, args, events):
    first = json.loads((work / "one.jsonl").read_bytes())
    port = next(iter(first["expect"]))
    expect = first["expect"][port]
    first["expect"][port] ^= 1
    (work / "wrong.jsonl").write_bytes(encoded(first))
    mode = "--events" if events else "--sim"
    proc = subprocess.run([*args, mode, "wrong.jsonl"], cwd=work, capture_output=True, timeout=30)
    at = "event 1" if events else "sample 1 phase=after"
    mark = f"E_MISMATCH: {at} signal={port} expected={expect ^ 1} actual={expect} "
    if proc.returncode != 1 or proc.stdout or mark.encode() not in proc.stderr:
        raise ValueError(f"wrong diagnostic {mark} {proc.stderr[:300]}")
    return dict(mark=mark, digest=sha256(proc.stderr).hexdigest())


def session(work, binary, case, one, want):
    process = launch(work, [binary, "--session-v1"])
    try:
        req = dict(case, version=1)
        key = "events" if req.pop("events") else "sim"

        def send(path, trace, hit):
            req[key] = path
            frame = b"[" + trace[:-1].replace(b"\n", b",") + b"]}\n"
            return exchange(process, encoded(req), frame, hit)

        send("one.jsonl", one, False)
        latency = send("checked.jsonl", want, True)
        status = Path(f"/proc/{process.pid}/status").read_text().splitlines()
        peak = next(int(s.split()[1]) for s in status if s.startswith("VmHWM:"))
        return latency, peak
    finally:
        stop(process)


def sample(work, binary, probe, case, options, meta, want, one, *, targets=FILES):
    cmd = [binary, *options]
    result = {}
    artifacts = {}

    def execute(key, args, trace=False):
        data, err, elapsed, peak = run(args, work)
        result[key+"_ns"], result[key+"_kib"] = elapsed, peak
        if trace:
            verify("rust", data, b"" if key == "probe" else err, want, meta["rows"])
        elif err:
            raise ValueError(f"{key}: {err[:300]}")
        return data, err

    mode = "--events" if case["events"] else "--sim"
    execute("cli", [*cmd, mode, "checked.jsonl", "--batch-size", "256"], True)
    result["session_ns"], result["session_kib"] = session(work, binary, case, one, want)
    _, report = execute("probe", [probe, "case.json", "checked.jsonl"], True)
    result.update(timings(report))
    for target in targets:
        path = work / target
        path.unlink(missing_ok=True)
        data, _ = execute(target, [*cmd, "--emit", target, "-o", target])
        if data or not path.stat().st_size:
            raise ValueError(f"invalid emitted artifact {target}")
        artifacts[target] = dict(bytes=path.stat().st_size, sha256=digest(path))
        if target in ("map", "netmap"):
            two = target == "map"
            formats = ["sv", "v"] if two else ["gates", "rtlil", "sv", "v"]
            flags = [a for name in formats for a in ("--verify-"+name, name)]
            raw, _ = execute("dual" if two else "four", [*cmd, "--verify-map", target, *flags])
            reply = json.loads(raw)
            if reply.get("ok") is not True or reply.get("verified") != ["map", *formats]:
                raise ValueError(f"unexpected map check {raw[:300]}")
    return result, artifacts


def order(index, r):
    """Swap base/test and rotate the replayed baseline through all positions."""
    result = ["base", "test"] if (r + index) % 2 else ["test", "base"]
    result.insert((index+r) % 3, "repeat")
    return result


def collect(j, cpus, programs, rounds, out):
    os.sched_setaffinity(0, {cpus[j]})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for i, (name, case, opts, meta, want, one) in enumerate(fixtures(work, programs["base"][0])):
            if i % len(cpus) != j:
                continue
            data = dict(input=meta, samples=[], cpu=cpus[j])
            for compiler, _ in programs.values():
                error = fault(work, [compiler, *opts], case["events"])
                if error != data.setdefault("fault", error):
                    raise ValueError(f"{name}: different first error")
            for r in range(1, rounds+1):
                labels = order(i, r) if "test" in programs else ["base"]
                for label in labels:
                    pair = programs["base" if label == "repeat" else label]
                    row, files = sample(work, *pair, case, opts, meta, want, one)
                    if files != data.setdefault("files", files):
                        raise ValueError(f"{name}: changed output artifacts at {label} {r}")
                    data["samples"].append(dict(round=r, label=label, values=row))
                print(name, r, round(row["four_ns"]/1e6, 1), "ms", flush=True)
            (out / f"{name}.json").write_text(json.dumps(data))

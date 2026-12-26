"""Compare every pin, including transient offers and partial sums."""
from hashlib import sha256
import json

from ..stage6a.oracle import _check, _unique_object
from ..stage7a.runner import invoke, success
from ..stage8b.simulation.trace import samples, stimuli, validate
from .audit import digest, transfers
from .project import OUTPUTS


def simulate(work, cmd, rows):
    (work / "inputs.jsonl").write_text(samples(rows))
    result = invoke(work, cmd, "--sim", "inputs.jsonl", "--batch-size", "31", timeout=120)
    lines = success(result).splitlines()
    if len(lines) != len(rows) + 1:
        raise ValueError("incomplete sample trace")
    _check(lines.pop(), dict(checked=0, engine="interpreter", samples=len(rows), status="ok"),
           "completion")
    observed = []
    first = None
    for n, (line, row) in enumerate(zip(lines, rows), 1):
        record = json.loads(line, object_pairs_hook=_unique_object)
        if (not isinstance(record, dict) or record.keys() != {"sample", "before", "after"}
                or type(record["sample"]) is not int or record["sample"] != n):
            raise ValueError(f"wrong record at sample {n}")
        for phase in ("before", "after"):
            got, want = record[phase], row[phase]
            if want is None and got is None:
                continue
            validate(got, OUTPUTS, False)
            for key in OUTPUTS:
                if got[key] is None:
                    raise ValueError(f"sample {n} {phase}: unknown {key}")
                if first is None and want[key] != got[key]:
                    first = dict(sample=n, phase=phase, pin=key, tag=want["tag"],
                                 expected=want[key], actual=got[key])
        observed.append(dict(inputs=row["inputs"], before=record["before"], after=record["after"]))
    return observed, first


def events(work, cmd, rows):
    (work / "events.jsonl").write_text(stimuli(rows))
    result = invoke(work, cmd, "--events", "events.jsonl", "--known-bits", timeout=120)
    lines = success(result).splitlines()
    count = len(rows) * 2
    if len(lines) != count + 1:
        raise ValueError("truncated event replay")
    _check(lines.pop(), dict(engine="interpreter", events=count, checked=0, status="ok"), "end")
    for i, line in enumerate(lines):
        record = json.loads(line, object_pairs_hook=_unique_object)
        if (not isinstance(record, dict) or record.keys() != {"event", "after"}
                or type(record["event"]) is not int or record["event"] != i+1):
            raise ValueError(f"wrong record at event {i+1}")
        got = record["after"]
        validate(got, OUTPUTS, True)
        if i == 0:  # Only the first low phase precedes a defined reset edge.
            continue
        want = rows[i//2][("before", "after")[i % 2]]
        for key, width in OUTPUTS.items():
            if got[key] != dict(value=want[key], known=(1 << width)-1):
                raise ValueError(f"event {i+1} {key}: {got[key]} expected {want[key]}")
    return dict(events=count, checked=count-1, sha256=sha256(result.stdout.encode()).hexdigest())


def verify(work, cmd, rows, sections, orc):
    observed, first = simulate(work, cmd, rows)
    if first:
        raise ValueError(f"first difference {first}")
    runs = [transfers(case, observed[i:j], cancel) for case, i, j, cancel in sections]
    status = "not_run"
    if orc:
        fail = invoke(work, [str(orc), *cmd[1:]], "--sim", "inputs.jsonl", "--engine", "orc")
        if (fail.returncode != 1 or fail.stdout or
                "E_TARGET: LLVM ORC does not support memory act0" not in fail.stderr):
            raise ValueError(f"expected explicit ORC refusal: {fail.stderr[:500]}")
        status = "E_TARGET"
    return dict(samples=len(rows), sha256=digest(observed), runs=runs,
                events=events(work, cmd, rows), orc=status)

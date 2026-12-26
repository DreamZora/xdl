"""Nested checked streams shared by all 7d.4 engine measurements."""

from hashlib import sha256
import json

from ..orc.measure import encoded
from .cases import prepare
from .sampling import CASES

ENGINES = ("interpreter", "orc")


def lengths(case, extended=False):
    count, _ = CASES[case.name]
    if extended:
        return 2*count, 4*count
    return 2, 64, 1024, count // 2, count, count * 2


def reset_before(case, lines, last):
    """End of the first stream, sampled with the *new* reset inputs."""
    pins = json.loads(lines[0])["inputs"]
    if "rst" not in pins:
        return None
    if pins["rst"] != 1:
        raise ValueError("second copy must begin with reset")
    if case.name == "fifo2":
        depth = 0
        for raw in lines:
            row = json.loads(raw)
            inputs = row["inputs"]
            if inputs["rst"]:
                depth = 0
            else:
                old = row["before"]
                depth += (old["ready_in"] * inputs["valid_in"]
                          - old["valid_out"] * inputs["ready_out"])
                if not 0 <= depth <= 2:
                    raise ValueError("invalid FIFO depth")
        return dict(last, ready_in=int(depth < 2 or pins["ready_out"]))
    # Pipe also has combinational backpressure. Its last ready_out is
    # already the level driven by the reset row. All other observed pins
    # of these frozen synchronous designs depend only on stored state.
    if case.name == "pipe" and json.loads(lines[-1])["inputs"]["ready_out"] != pins["ready_out"]:
        raise ValueError("unexpected pipeline boundary")
    return last


def series(case, work, extended=False):
    """Write case.json and checked.jsonl. Yield count, input hash and both traces."""
    count, rust, _, original = prepare(case, work)
    path = work / "checked.jsonl"
    lines = path.read_bytes().splitlines(keepends=True)
    observations = rust.splitlines(keepends=True)[:-1]
    if len(lines) != count or len(observations) != count:
        raise ValueError("incomplete independent stream")
    old = reset_before(case, lines, json.loads(observations[-1])["after"])
    sizes = lengths(case, extended)
    for i in range(count, sizes[-1]):
        # Only the reset row can differ in subsequent copies. All following
        # outputs follow from that reset, with continuous sample numbering.
        pos = i % count
        row = json.loads(lines[pos])
        if pos == 0 and old is not None:
            row["before"] = old
        lines.append(encoded(row) if pos == 0 else lines[pos])
        observations.append(encoded(dict(sample=i+1, before=row.get("before"),
                                         after=row["expect"])))
    for n in sizes:
        checked = b"".join(lines[:n])
        sha = sha256(checked).hexdigest()
        if n == count and sha != original:
            raise ValueError("changed frozen input")
        path.write_bytes(checked)
        trace = b"".join(observations[:n])
        want = {engine: trace + encoded(dict(engine=engine, status="ok", checked=n, samples=n))
                for engine in ENGINES}
        yield n, sha, want

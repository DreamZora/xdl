"""Independent four-stage conveyor model and hidden acceptance checks."""
from collections import deque
import json
from random import Random
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.evidence import read_bytes
from experiments.stage78lang.replay import call, require

HERE = Path(__file__).resolve().parent
SUBMISSIONS = "088601e74c3ab2cb2b474727edfc81658248b88f960ee5fa7b2073fdd16de7c4"


def stream():
    rng = Random(7291)
    yield 1, 0, 0
    for n in range(1, 11):
        for _ in range(n):
            yield 0, 1, 0
        yield 1, 1, 1
    for i in range(2048):
        if i < 256:
            yield 0, 1, 1
        else:
            yield int(i % 113 == 0), rng.randrange(2), rng.randrange(2)
    for _ in range(12):
        yield 0, 0, 1


def rows():
    a, b, c, d = deque(), deque(), deque(), deque()
    accepted, delivered, killed, seq = [], [], [], 0
    outstanding = deque()
    stalled = False
    samples = []

    def pins():
        d_ready = len(d) < 3 or sink
        c_ready = len(c) < 2 or d_ready
        ab = int((a or valid) and len(b) < 2)
        bc = int(bool(b) and c_ready)
        cd = int(bool(c) and d_ready)
        return dict(ready_in=int(not a), valid_out=int(bool(d)), data_out=d[0] if d else 0,
                    hops=ab * 4 + bc * 2 + cd, counts=len(c) * 4 + len(d))

    for rst, offered, sink in stream():
        valid = int(stalled or offered)
        data = (67 * seq + 11) % 256
        row = dict(inputs=dict(rst=rst, valid_in=valid, data_in=data, ready_out=sink))
        before = pins()
        if samples:
            row["before"] = before
        if rst:
            stalled = False
            killed.extend(outstanding)
            outstanding.clear()
            for queue in (a, b, c, d):
                queue.clear()
        else:
            stalled = bool(valid and not before["ready_in"])
            if valid and not stalled:
                a.append(data)
                accepted.append(data)
                outstanding.append(data)
                seq += 1
            if sink and d:
                delivered.append(d.popleft())
                require(delivered[-1] == outstanding.popleft(), "delivery order")
            for mask, source, target in ((1, c, d), (2, b, c), (4, a, b)):
                if before["hops"] & mask:
                    target.append(source.popleft())
            require(list(d) + list(c) + list(b) + list(a) == list(outstanding), "inventory")
        row["expect"] = pins()
        samples.append(row)
    require(not outstanding and len(accepted) == len(delivered) + len(killed), "drain")
    require({row["before"]["hops"] for row in samples[1:]} == set(range(8)), "missing transfer mask")
    return samples, dict(accepted=len(accepted), delivered=len(delivered), cancelled=len(killed))


def evaluate(exe, library):
    samples, counts = rows()
    report = dict(counts=counts, edges=len(samples), attempts={})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        stim = work / "stim.jsonl"
        stim.write_text("".join(json.dumps(row) + "\n" for row in samples))
        for version in ("manual", "usinglib"):
            for draft in ("first", "final"):
                path = HERE / version / f"{draft}.xum"
                key = version + "/" + draft
                original = Path("experiments/stage93/flow/edit") / version / f"{draft}.xdl"
                require(path.read_bytes() == read_bytes(SUBMISSIONS, original), f"changed submission {key}")
                log = read_bytes(SUBMISSIONS, original.with_suffix(".log")).decode()
                if "E_" in log and draft == "first":
                    report["attempts"][key] = log.splitlines()[0]
                    continue
                command = (exe, path, "--library-root", library)
                actual = [json.loads(line) for line in call(work, *command, "--sim", stim).splitlines()]
                expected = [dict(after=r["expect"], before=r.get("before"), sample=i)
                            for i, r in enumerate(samples, 1)]
                expected.append(dict(checked=len(samples), samples=len(samples),
                                     engine="interpreter", status="ok"))
                require(actual == expected, key)
                ir = json.loads(call(work, *command, "--emit", "ir"))
                report["attempts"][key] = dict(
                    lines=sum(bool(s.strip()) and not s.lstrip().startswith("//")
                              for s in path.read_text().splitlines()),
                    definitions=sorted(ir["definitions"]) if ir["format"] == "xumi-project-v1" else [ir["module"]])
    return report

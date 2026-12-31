"""Host-side oracle: python3 check.py /path/to/xumi /path/to/yosys."""
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
XUMI, YOSYS = (str(Path(tool).resolve()) for tool in sys.argv[1:])
TICKETS = [json.loads(line)["inputs"] for line in (HERE / "tickets.jsonl").read_text().splitlines()]


def run(*command, code=0):
    result = subprocess.run(command, cwd=HERE, capture_output=True, text=True, timeout=60)
    if result.returncode != code:
        raise AssertionError((command, code, result.returncode, result.stdout, result.stderr))
    return result.stdout


def stimulus(path, inputs):
    path.write_text("".join(json.dumps({"inputs": pins}) + "\n" for pins in inputs))
    return path


def samples(source, mode, path):
    rows = [json.loads(line) for line in run(XUMI, source, mode, path).splitlines()]
    assert rows.pop()["status"] == "ok"
    return rows


def handshakes():
    # For Tickets all three outputs depend only on state. Ignore reset events.
    rows = samples("tickets.xum", "--events", "tickets.jsonl")
    assert len(rows) == len(TICKETS) == 65
    issued, claimed = [], []
    for i, pins in enumerate(TICKETS):
        if pins["rst"]:
            continue
        prev, before = TICKETS[i - 1], rows[i - 1]["after"]
        if not prev["w"] and pins["w"] and pins["push"] and before["space"]:
            issued.append((i, pins["ticket"]))
        if prev["r"] and not pins["r"] and pins["take"] and before["valid"]:
            claimed.append((i, before["receipt"]))
    assert issued == [(9, 37), (11, 10), (13, 61), (19, 4), (33, 55),
                      (35, 44), (47, 37), (49, 37), (57, 8)], issued
    assert claimed == [(19, 37), (23, 10), (25, 61), (27, 4),
                       (53, 37), (55, 37), (63, 8)], claimed


def paired(directory):
    # Prefix length; blocked event (zero based); status; ledger; mismatch (one based).
    cases = [
        (8, None, "not_triggered", 0, 0, 0, [], None),
        (20, None, "pending", 4, 1, 0, [10, 61, 4], None),
        (38, None, "sampled", 6, 4, 2, [], None),
        (62, None, "pending", 9, 6, 2, [8], None),
        (65, None, "sampled", 9, 7, 2, [], None),
        (65, 19, "counterexample", 4, 1, 0, [10, 61, 4], (24, 10, 37)),
        (65, 53, "counterexample", 9, 6, 2, [8], (60, 8, 37)),
    ]
    for n, fault, status, rx, tx, cancelled, pending, first in cases:
        inputs = TICKETS[:n]
        if fault is not None:
            inputs[fault] = dict(inputs[fault], block=1)
        path = stimulus(directory / "events.jsonl", inputs)
        code = {"sampled": 0, "counterexample": 1}.get(status, 3)
        for group in ("explicit", "native"):
            script = f"pair/{group}/check.sh"
            got = json.loads(run("sh", script, XUMI, "tickets.xum", path, code=code))
            keys = ["status", "accepted", "delivered", "cancelled", "pending"]
            assert [got[k] for k in keys] == [status, rx, tx, cancelled, pending], (script, n, got)
            if first:
                assert tuple(got["first"][k] for k in ("sample", "expected", "actual")) == first
                if group == "native":
                    assert got["inputs"] == inputs[:first[0]]
                    assert got["trace"]["path"] == "Tickets.receipt"
                    assert got["trace"]["event"] == first[0]
                    assert got["trace"]["active"][0]["domain"] == "claim"
        print(n, fault, status, rx, tx, cancelled, pending, first)


def formal(directory):
    route = [
        {"a": a, "b": b, "sel": s} for a, b, s in itertools.product(range(64), range(64), range(2))
    ]
    path = stimulus(directory / "routes.jsonl", route)
    expected = [p["a"] if p["sel"] else p["b"] for p in route]
    for design in ("route.xum", "route_swap.xum"):
        rows = samples(design, "--sim", path)
        assert [row["after"]["receipt"] for row in rows] == expected
    solver = ["--yosys", YOSYS, "--depth", "8"]
    proof = json.loads(run(XUMI, "verify", "route.xum", "--equiv", "route_swap.xum", *solver))
    assert proof["status"] == "proved"
    print("route", len(expected), proof["status"], proof["solver"])

    source = (HERE / "stamp.xum").read_text()
    masked, flip = directory / "masked.xum", directory / "flip.xum"
    masked.write_text(source.replace("= ticket\n", "= ticket & 63\n"))
    flip.write_text(source.replace("= ticket\n", "= ticket ^ 1\n"))
    equiv = [XUMI, "verify", "stamp.xum", "--equiv"]
    bound = json.loads(run(*equiv, masked, *solver))
    assert (bound["status"], bound["first"], bound["last"]) == ("bounded", 2, 8)
    diff = json.loads(run(*equiv, flip, *solver, code=1))["checks"]["equivalence"]
    assert diff["status"] == "counterexample"
    past = ["--past", "ticket", "receipt", "--formal", "sv", *solver]
    proof = json.loads(run(XUMI, "properties", "stamp.xum", *past))
    assert proof["status"] == "proved" and proof["obligation_checked"]
    bad = json.loads(run(XUMI, "properties", flip, *past, code=1))
    assert bad["status"] == bad["replay"]["status"] == "counterexample"
    first = bad["replay"]["first"]
    assert first["sample"] == 3 and first["phase"] == "before"
    replay = diff["replay"]["samples"][-1]
    assert replay["step"] == diff["step"]
    for pins, step, expected, actual in [
        (diff["inputs"], diff["step"], replay["expected"]["receipt"], replay["actual"]["receipt"]),
        (bad["inputs"], first["sample"], first["expected"], first["actual"]),
    ]:
        path = stimulus(directory / "witness.jsonl", pins)
        previous = pins[step - 2]
        assert not previous["rst"]
        assert expected == previous["ticket"] and actual == expected ^ 1
        assert samples("stamp.xum", "--sim", path)[step - 1]["before"]["receipt"] == expected
        assert samples(flip, "--sim", path)[step - 1]["before"]["receipt"] == actual
    print("stamp", bound["status"], proof["status"], first)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        handshakes()
        paired(Path(temp))
        formal(Path(temp))

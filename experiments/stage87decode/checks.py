"""Correct-prefix, strict decoding, recovery, and explicit engine boundaries."""
import json

from ..stage72 import require
from ..stage74 import encoded
from ..stage87counter.__main__ import child
from . import sha

INVALID = {
    "null": "expected unsigned", "true": "expected unsigned", "-1": "expected unsigned",
    "-0": "expected unsigned", "1.0": "expected unsigned", "1e1": "expected unsigned",
    '"1"': "expected unsigned", "01": "invalid number", '1,"data_in":2': "duplicate port",
    r'1,"data_\u0069n":2': "duplicate port", "18446744073709551616": "does not fit 8 bits",
}


def mismatch(case, index):
    row = json.loads(case.lines[index-1])
    name = "y" if case.name == "alu" else "data_out"
    phase = "before" if "before" in row and index == 1024 else "after"
    expected = row["before" if phase == "before" else "expect"]
    actual = expected[name]
    expected[name] ^= 1
    if phase == "before":
        row["expect"][name] ^= 1
    event = dict(kind=case.kind, index=index, phase=phase, signal=name, actual=actual,
                 expected=actual ^ 1, inputs=row["inputs"])
    return encoded(row), event


def controls(case):
    for index in (1024, 1025):
        line, event = mismatch(case, index)
        yield str(index), index, line, "E_MISMATCH", event, f"signal={event['signal']}"
    if case.name == "pipe":
        for token, msg in INVALID.items():
            line = case.lines[0].replace(b'"data_in":17', b'"data_in":' + token.encode())
            yield token, 2, line, "E_VECTOR", dict(index=2, kind="sample"), msg


def check_diag(case, entry, result):
    key, index, line, code, event, msg = entry
    diag = result["diagnostic"]
    # The drive's ternary operator, over-wide input's port, or enclosing module.
    if code == "E_MISMATCH":
        place = (26, 23, 24) if case.top == "Alu32" else (16, 29, 30)
    else:
        place = (2, 54, 61) if msg == "does not fit 8 bits" else (1, 8, 16)
    primary = dict(file=case.source, line=place[0], column=place[1], end_column=place[2])
    require(diag["code"] == code and encoded(diag["event"]) == encoded(event)
            and diag["instance"] == case.top and diag["primary"] == primary
            and diag["params"] == ({"W": 8} if case.top == "Pipeline" else {})
            and diag["secondary"] == dict(line=index, column=1, end_column=len(line), file="bad")
            and msg in diag["message"] and result["prefix"] == sha(b",".join(case.views[:index-1]))
            and result["recovered"] is True, f"{case.name} {key}: wrong first error or recovery")


def exercise(root, case, exe, label):
    engine = "orc" if label in ("orc", "jit_probe") else "interpreter"
    results = {}
    with child(root, exe, 1) as proc:
        def send(file):
            proc.stdin.write(case.request(file, engine))
            proc.stdin.flush()
            raw = proc.stdout.readline()
            if label in ("probe", "fast_probe") or label == "jit_probe" and file:
                require(proc.stderr.readline(), "missing probe")
            return raw

        require(json.loads(send(None))["rebuilt"] == [case.top], "cold build")
        require(send(case.file(2)) == case.gold[2, engine, False], "warmup")
        for entry in controls(case):
            key, index, line, *_ = entry
            # A later malformed line may already be in ORC's 1024-row read-ahead.
            (root / "bad").write_bytes(b"".join(case.lines[:index-1]) + line + b"{broken\n")
            raw = send("bad")
            reply = json.loads(raw)
            prefix = b",".join(case.views[:index-1])
            require(reply["ok"] is False and b'"trace":[' + prefix + b"]" in raw, "wrong prefix")
            results[key] = dict(prefix=sha(prefix), diagnostic=reply["diagnostic"],
                                recovered=send(case.file(2)) == case.gold[2, engine, True])
            check_diag(case, entry, results[key])
    return results


def wide():
    # Exercise 19-digit conversion, both sides of u64::MAX, and a full 129-bit value.
    values = (0, 10**19-1, 10**19, 2**64-1, 2**64, 2**129-1, 0)
    old, first = None, 0
    for i, value in enumerate(values):
        row = dict(inputs=dict(data_in=value, rst=int(i == 0), valid_in=1))
        if i:
            row["before"] = old
        old = dict(valid_out=int(i > 1), data_out=first)
        first = value
        yield dict(row, expect=old)


def limits(root, pipe, event, programs):
    rows = list(wide())
    (root / "wide").write_bytes(b"".join(map(encoded, rows)))
    wanted = [dict(sample=i, before=r.get("before"), after=r["expect"]) for i, r in enumerate(rows, 1)]
    wanted.append(dict(samples=len(rows), checked=len(rows), status="ok", engine="interpreter"))
    results = {}
    for label in ("base", "fast", "llvm"):
        case = event if label == "llvm" else pipe
        with child(root, programs[label], 1) as proc:
            def send(data):
                proc.stdin.write(data)
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())

            bad = send(case.request(case.file(2), "orc"))
            msg = "explicit clock events" if case.events else "--features llvm-orc"
            require(bad["ok"] is False and bad["trace"] == []
                    and bad["diagnostic"]["code"] == "E_TARGET"
                    and msg in bad["diagnostic"]["message"], "silent engine fallback")
            retry = send(case.request(case.file(2)))
            require(retry["ok"] is True and encoded(retry["trace"]) ==
                    encoded(json.loads(case.gold[2, "interpreter", False])["trace"]), "retry")
            if label == "llvm":
                rejected = send(pipe.request("wide", "orc", params={"W": 129}))
                require(rejected["ok"] is False and rejected["trace"] == []
                        and rejected["diagnostic"]["code"] == "E_TARGET" and
                        "got 129 bits" in rejected["diagnostic"]["message"], "wide ORC")
                results["wide_orc"] = rejected["diagnostic"]["message"]
            good = send(pipe.request("wide", params={"W": 129}))
            require(good["ok"] is True and encoded(good["trace"]) == encoded(wanted), "wide")
            results[label] = dict(rejection=bad["diagnostic"]["message"], retry=True,
                                  wide=sha(encoded(good["trace"])))
    return results

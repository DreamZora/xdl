"""Generate complete V1 responses independently, including diagnostic order and spans."""
import json

from ..stage74 import encoded
from ..stage87decode.checks import mismatch as old_mismatch
from . import LENGTHS, Pairing, fields, mismatch, sha


def failure(case, line, event, code, place, message):
    index = event["index"]
    params = {} if case.name == "alu" else {"W": getattr(case, "width", 8)}
    primary = dict(file=case.source, line=place[0], column=place[1], end_column=place[2])
    secondary = dict(file="bad", line=index, column=1, end_column=len(line))
    diag = dict(code=code, event=event, instance=case.top, message=message, params=params,
                primary=primary, secondary=secondary)
    head = encoded(dict(version=1, diagnostic=diag, ok=False))[:-2]
    prefix = b",".join(case.views[:index-1])
    bad = b"".join(case.lines[:index-1]) + line + b"{broken\n"
    return bad, head + b',"trace":[' + prefix + b']}\n'


def wrong(case, index):
    if isinstance(case, Pairing):
        line, event = mismatch(case, index)
        place = (23, 30, 38)
    else:
        line, event = old_mismatch(case, index)
        place = (26, 23, 24) if case.name == "alu" else (16, 29, 30)
    position = f"event {index}" if case.events else f"sample {index} phase={event['phase']}"
    args = encoded(event["inputs"]).decode().rstrip()
    params = {} if case.name == "alu" else {"W": getattr(case, "width", 8)}
    message = (f"{position} signal={event['signal']} expected={event['expected']} "
               f"actual={event['actual']} inputs={args} in {case.top} {json.dumps(params)}")
    return failure(case, line, event, "E_MISMATCH", place, message)


def invalid(case):
    """Mutate the wire bytes so neither JSON round-tripping nor escaping drops duplicates."""
    def vector(line, message, position=(2, 8, 15), index=2):
        return failure(case, line, dict(index=index, kind="sample"), "E_VECTOR", position,
                       f"sample {index}: {message}")

    raw = case.lines[1]
    for token in ("null", "true", "-0", "-1", "1.0", "1e1", '"1"', "01"):
        line = raw.replace(b'"tag":5', b'"tag":' + token.encode())
        column = line.index(b'"tag":') + len('"tag":') + len(token)
        msg = "invalid number" if token == "01" else f"expected unsigned integer for tag, got {token}"
        yield token, vector(line, f"{msg} at line 1 column {column}")
    for group, field, extra in (
            ("inputs", "tag", b',"tag":1'), ("inputs", "tag", br',"ta\u0067":1'),
            ("before", "id", br',"i\u0064":1'), ("expect", "id", b',"id":1')):
        key = f'"{field}":'.encode()
        start = raw.index(key, raw.index(f'"{group}":'.encode()))
        end = raw.index(b",", start)
        line = raw[:end] + extra + raw[end:]
        msg = f"duplicate port {field} at line 1 column {end+len(extra)}"
        yield group + extra.decode(), vector(line, msg)
    for field, size, position in (("tag", 11, (4, 40, 43)), ("word", case.width, (4, 22, 26))):
        row = json.loads(raw)
        row["inputs"][field] = 2**size
        msg = f"input {field}={2**size} does not fit {size} bits"
        yield f"overflow-{field}", vector(encoded(row), msg, position)
    # The previous batch is complete. This time a decode error must win.
    raw = case.lines[1024]
    key = raw.index(b'"tag":') + len('"tag":')
    line = raw[:key] + b"-1" + raw[raw.index(b",", key):]
    msg = f"expected unsigned integer for tag, got -1 at line 1 column {key+2}"
    yield "1025-negative", vector(line, msg, index=1025)


def blocked():
    diag = dict(code="E_TARGET", event=None, instance="Pairing.data", params={"W": 129},
                message="LLVM ORC supports values up to 128 bits, got 129 bits",
                primary=dict(file="Fifo2.xdl", line=2, column=54, end_column=61), secondary=None)
    return encoded(dict(version=1, diagnostic=diag, ok=False))[:-2] + b',"trace":[]}\n'


def sequence(case, engine="interpreter", controls=False, root=None):
    n = LENGTHS[case.name]
    yield "source", case.request(), fields(case, build=True)

    def ok(key, size, hit=True):
        return key, case.request(case.file(size), engine), case.gold[size, engine, hit]

    if engine == "reject":
        yield "reject", case.request(case.file(2), "orc"), blocked()
        engine = "interpreter"
    yield ok("cold", 2, False)
    yield ok("long", n)
    yield ok("reuse", 2)
    faults = {"error": wrong(case, 1025)}
    if controls:
        faults["1024"] = wrong(case, 1024)
        if isinstance(case, Pairing):
            faults.update(invalid(case))
    for key, (bad, expected) in faults.items():
        if root:
            (root / "bad").write_bytes(bad)
        yield key, case.request("bad", engine), expected
        yield ok("repair" if key == "error" else "repair-" + key, 2)
    yield ok("again", n)


def fingerprints(sequence):
    return {key: [sha(req), sha(reply)] for key, req, reply in sequence}

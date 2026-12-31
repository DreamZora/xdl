"""Checked V1 transactions. Produce oracle rows before invoking either binary."""
from itertools import islice
import json
from pathlib import Path
import subprocess

from ..stage72 import require
from ..stage74 import encoded, expect
from ..stage87counter.__main__ import child, exchange
from .orc import HERE, CASES, stream, cdc

ROOT = Path(__file__).resolve().parents[2]
FORMATS = ("sv", "v", "rtlil", "gates")
MAPPED = (*FORMATS, "netmap")
CASES100 = ("mac", "cdc", "pair")


def counters(width, step):
    a = b = 0
    for i in range(32):
        pins = dict(en_a=int(i % 3 == 1), en_b=int(i % 4 > 1), rst=int(i in (0, 26)))
        row = {"inputs": pins}
        if i:
            row["before"] = dict(a=a, b=b)
        if pins["rst"]:
            a = b = 0
        else:
            a = (a + step * pins["en_a"]) % 2**width
            b = (b + step * pins["en_b"]) % 2**(2*width)
        yield row | dict(expect=dict(a=a, b=b))


def fixture(root, case):
    """(request, expected rows, optional first fault) in user editing order."""
    def save(path, rows):
        (root / path).write_bytes(b"".join(encoded(r) for r in rows))
    if case == "pair":
        for src, dest in (("hierarchy/Pair.xum", "Pair.xum"), ("hierarchy/Lane.xum", "Lane.xum"),
                          ("counter/next.xum", "Counter.xum")):
            (root / dest).write_bytes((ROOT / "examples" / src).read_bytes())
        req = dict(version=1, top="Pair.xum", libs=["Lane.xum", "Counter.xum"])
        leaf = root / "Counter.xum"
        text = leaf.read_text()
        require(text.count("count +% 1") == 1, "leaf edit site changed")

        def edit(expr):
            return {"overlays": {str(leaf): text.replace("count +% 1", expr)}}

        yield "check", req, None
        for label, w, step, change in (("first", 8, 1, {}), ("leaf", 8, 2, edit("count +% 2")),
                                      ("undo", 8, 1, {}), ("width", 16, 1, dict(params={"W": 16})),
                                      ("restore", 8, 1, {}), ("error", 8, 1, edit("missing +% 1")),
                                      ("repair", 8, 1, {})):
            rows = list(counters(w, step))
            save(label, rows)
            yield label, req | change | dict(sim=label), rows
    else:
        top = case + ".xum"
        (root / top).write_bytes((HERE / top).read_bytes())
        req = dict(version=1, top=top, params=CASES["mac1"] if case == "mac" else {})
        mode = "sim" if case == "mac" else "events"
        rows = [row for row, _ in islice(stream("mac1"), 4096)] if case == "mac" else cdc()[2]
        signal = "dout" if case == "mac" else "ri"
        save("short", rows[:2])
        save("full", rows)
        bad = rows[1024]
        flipped = bad["expect"] | {signal: bad["expect"][signal] ^ 1}
        save("bad", rows[:1024] + [bad | dict(expect=flipped)])
        with (root / "bad").open("ab") as f:
            f.write(b"{invalid\n")
        yield "check", req, None
        for label, path in (("first", "short"), ("reuse", "short"), ("long", "full"),
                            ("error", "bad"), ("repair", "short")):
            yield label, req | {mode: path}, rows[:2] if path == "short" else rows
    yield "four", req | dict(emit=FORMATS), None
    yield "map", req | dict(emit=["netmap"]), None
    yield "all", req | dict(emit=MAPPED), None


def check_fault(reply, case, want, rows):
    diag = reply["diagnostic"]
    require(reply["ok"] is False, case)
    if case == "pair":
        require(diag["code"] == "E_NAME" and diag["primary"] == dict(
            file="Counter.xum", line=7, column=44, end_column=51)
            and diag["instance"] == "Pair.narrow.counter", str(diag))
    else:
        event = diag["event"]
        key = "dout" if case == "mac" else "ri"
        actual = rows[1024]["expect"][key]
        require(diag["code"] == "E_MISMATCH" and diag["secondary"]["line"] == 1025 and
                event["index"] == 1025 and event["signal"] == key and event["actual"] == actual
                and event["expected"] == actual ^ 1 and event["inputs"] == rows[1024]["inputs"]
                and reply["trace"] == want[:1024], str(diag))
    return diag


def clean(root, exe, req):
    """Verify artifacts against independent clean CLI invocations and reject a stale source."""
    args = [exe, req["top"]]
    for lib in req.get("libs", ()):
        args.extend(("--lib", lib))
    for k, val in req.get("params", {}).items():
        args.extend(("-P", f"{k}={val}"))
    if (root / "full").is_file():
        mode = "--events" if req["top"] == "cdc.xum" else "--sim"
        rows = (root / "full").read_bytes().splitlines()
        wanted = expect(rows, mode == "--events")
        prefix = b"".join(wanted.splitlines(keepends=True)[:1024])
        for batch in ("1", "256"):
            cmd = [*args, "--batch-size", batch, mode]
            observed = subprocess.check_output([*cmd, "full"], cwd=root, timeout=20)
            require(observed == wanted, "batch altered the trace")
            bad = subprocess.run([*cmd, "bad"], cwd=root, capture_output=True, timeout=20)
            require(bad.returncode == 1 and bad.stdout == prefix and b"E_MISMATCH" in bad.stderr
                    and b"1025" in bad.stderr, "batch changed the first error")
    files = {}
    verify = [*args, "--verify-map", "netmap"]
    for target in MAPPED:
        data = subprocess.check_output([*args, "--emit", target], cwd=root, timeout=20)
        (root / target).write_bytes(data)
        if target == "netmap":
            files[target] = json.loads(data)
        else:
            files[target] = data.decode()
            verify.extend(("--verify-" + target, target))
    require(json.loads(subprocess.check_output(verify, cwd=root, timeout=20))["ok"], "verification")
    top = root / req["top"]
    src = top.read_bytes()
    top.write_bytes(src + b"// move source\n")
    try:
        proc = subprocess.run(verify, cwd=root, capture_output=True, timeout=20)
        require(proc.returncode == 1 and b"E_STALE_MAP" in proc.stderr, "accepted stale source")
    finally:
        top.write_bytes(src)
    return files


def check(root, tools, case):
    """First prove the reference response, then use its exact bytes for timed repetitions."""
    steps = list(fixture(root, case))
    frames = []
    details = {}
    reference = tools["base"]
    files = clean(root, reference, steps[0][1])
    commands = [(key, encoded(req)) for key, req, _ in steps]
    with child(root, reference, 1) as proc:
        for (key, data), (_, req, rows) in zip(commands, steps, strict=True):
            raw, _ = exchange(proc, data, False)
            reply = json.loads(raw)
            frames.append((key, data, raw))
            want = None
            if rows:
                want = [json.loads(line) for line in expect(
                    [encoded(row) for row in rows], "events" in req).splitlines()]
            if key == "error":
                details[key] = check_fault(reply, case, want, rows)
                continue
            require(reply["ok"] and reply["artifacts"] == {k: files[k] for k in req.get("emit", ())}
                    and reply.get("trace") == want, f"{case} {key}: inconsistent result")
            require(reply["plan_reused"] == (key in ("reuse", "long", "repair")),
                    f"{case} {key}: plan reuse")
            expected = {"check": 5, "leaf": 5, "undo": 5, "width": 3, "restore": 3}
            n = expected.get(key, 0) if case == "pair" else int(key == "check")
            require(len(reply["rebuilt"]) == n, f"{case} {key}: invalidation")
            details[key] = dict(rebuilt=reply["rebuilt"], reused=reply["reused"],
                                rows=len(rows or ()), bytes=len(raw))
    for exe in set(tools.values()) - {reference}:
        require(clean(root, exe, steps[0][1]) == files, "clean command output changed")
        with child(root, exe, 1) as proc:
            for key, data, wanted in frames:
                raw, _ = exchange(proc, data, False)
                require(raw == wanted, f"{case} {key} response differs: {raw[:300]!r}")
    return frames, details

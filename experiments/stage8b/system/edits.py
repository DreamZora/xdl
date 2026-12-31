"""Switch firmware without changing hardware, then edit the RAM guard word."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

from ...mcu.replay import files
from ...stage6a.oracle import _unique_object
from ...stage7a.runner import invoke, success
from ...stage7d.edits import finish, launch
from . import IMAGES, image_text, prepare, vectors_text

SENTINEL = 0xa55a7ec1


def _trace(rows):
    items = [dict(sample=n, after=after, before=before)
             for n, (_, after, before) in enumerate(rows, 1)]
    items.append(dict(samples=len(rows), checked=len(rows), engine="interpreter", status="ok"))
    return json.dumps(items, sort_keys=True, separators=(",", ":")).encode() + b"}\n"


def _states(irq, poll):
    rows = irq.rows.copy()
    pins, post, pre = rows[-1]
    if pins["scan_addr"] != 255 or pre["probe_ram"] or post["probe_ram"]:
        raise ValueError("expected zero at the last guard word")
    rows[-1] = pins, dict(post, probe_ram=SENTINEL), dict(pre, probe_ram=SENTINEL)
    code = image_text(irq.reference.rom)
    data = image_text(irq.reference.ram)
    changed = image_text(irq.reference.ram[:-4] + SENTINEL.to_bytes(4, "little"))
    return [
        ("irq", code, data, irq.rows, set(irq.graph)),
        ("unchanged", code, data, irq.rows, set()),
        ("poll", image_text(poll.reference.rom), data, poll.rows, {"NativeMcu", "BootRom"}),
        ("restore_code", code, data, irq.rows, {"NativeMcu", "BootRom"}),
        ("guard", code, changed, rows, {"NativeMcu", "ScratchRam"}),
        ("invalid", code, changed[:-9] + "invalid\n", rows, None),
        ("repair", code, changed, rows, set()),
        ("restore_data", code, data, irq.rows, {"NativeMcu", "ScratchRam"}),
    ]


def _decode(raw, expected_trace, graph, rebuilt):
    if rebuilt is None:
        result = json.loads(raw, object_pairs_hook=_unique_object)
        diag = result["diagnostic"]
        if (result["ok"] is not False or diag["code"] != "E_IMAGE"
                or diag["instance"] != "NativeMcu.scratch"
                or diag["primary"]["file"] != "data.hex" or diag["primary"]["line"] != 256
                or diag["secondary"]["file"] != "ScratchRam.xdl" or "trace" in result):
            raise ValueError(f"unexpected malformed image response {raw[:400]}")
        return result
    header, sep, body = raw.partition(b',"trace":')
    if not sep or body != expected_trace:
        raise ValueError(f"missing or changed observation {raw[:160]}")
    result = json.loads(header + b"}", object_pairs_hook=_unique_object)
    if (result["version"] != 1 or result["ok"] is not True or result["top"] != "NativeMcu"
            or result["plan_reused"] is not (not rebuilt)
            or sorted(result["rebuilt"]) != sorted(rebuilt)
            or sorted(result["reused"]) != sorted(graph.keys() - rebuilt)):
        raise ValueError(f"unexpected plan or definition reuse: {result.get('rebuilt')}")
    return result["artifacts"]


def _stale(work, command, label):
    symbol = {"poll": "CODE", "guard": "DATA", "repair": "DATA"}.get(label)
    proc = invoke(work, command, "--verify-map", "irq.map")
    if symbol:
        if (proc.returncode != 1 or proc.stdout or "E_STALE_MAP" not in proc.stderr
                or f'changed input "{symbol}"' not in proc.stderr):
            raise ValueError(f"{label}: did not reject stale map for {symbol}")
    else:
        success(proc)
    return symbol


def measure(compiler):
    with TemporaryDirectory(prefix="xumi-edits-") as tmp:
        work = Path(tmp)
        irq = prepare(work, "r6a2", "irq")
        other = work / "poll"
        other.mkdir()
        poll = prepare(other, "r6a2", "poll")
        if files(work) != files(other) or irq.args != poll.args:
            raise ValueError("firmware switch changed the hardware")
        return _measure(work, compiler, irq, poll)


def _measure(work, compiler, irq, poll):
    cmd = [compiler, *irq.args]
    saved = success(invoke(work, cmd, "--emit", "map"))
    (work / "irq.map").write_text(saved)
    top = irq.args[0]
    message = (json.dumps(dict(version=1, top=top, libs=sorted(files(work).keys() - {top}),
                               images=IMAGES, engine="interpreter", sim="vectors.jsonl",
                               emit=["sv", "v"])) + "\n").encode()
    session = [compiler, "--session-v1"]
    warm = launch(work, session)
    report, costs, hashes = {}, {}, {}
    try:
        for i, (label, code, data, rows, changed) in enumerate(_states(irq, poll)):
            (work / "vectors.jsonl").write_text(vectors_text(SimpleNamespace(vectors=rows)))
            trace = _trace(rows) if changed is not None else None
            replies = {}
            times = {}
            for mode in (("cold", "warm") if not i % 2 else ("warm", "cold")):
                start = perf_counter_ns()
                (work / IMAGES["CODE"]).write_text(code)
                (work / IMAGES["DATA"]).write_text(data)
                process = launch(work, session) if mode == "cold" else warm
                process.stdin.write(message)
                process.stdin.flush()
                raw = process.stdout.readline()
                times[mode+"_ns"] = perf_counter_ns() - start
                if mode == "cold":
                    finish(process, int(changed is None))
                rebuilt = set(irq.graph) if mode == "cold" and changed is not None else changed
                replies[mode] = _decode(raw, trace, irq.graph, rebuilt)
            if replies["warm"] != replies["cold"]:
                raise ValueError(f"{label}: changed RTL or diagnostic in warm session")
            costs[label] = times
            if changed is None:
                report[label] = replies["warm"]["diagnostic"]
                continue
            stale = _stale(work, cmd, label)
            key = stale or "original"
            outputs = {k: sha256(replies["warm"][k].encode()).hexdigest() for k in ("sv", "v")}
            if outputs != hashes.setdefault(key, outputs):
                raise ValueError(f"{label}: rollback changed RTL")
            if stale and any(v == hashes["original"][k] for k, v in outputs.items()):
                raise ValueError(f"{label}: stale RTL after image change")
            report[label] = dict(samples=len(rows), rejected_map=stale, rebuilt=sorted(changed),
                                 plan_reused=not changed, outputs=outputs)
        finish(warm, 1)  # One intentionally rejected image during the session.
    finally:
        if warm.poll() is None:
            warm.kill()
            warm.wait()
    return report, costs

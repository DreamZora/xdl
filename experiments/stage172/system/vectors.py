"""Freeze the portable SV vectors and audit the real sampler's event ledger."""
from collections import Counter, deque
import json
from pathlib import Path

from experiments.stage78lang import require
from .oracle import INPUTS, STATION, POLICY, suite

HERE = Path(__file__).resolve().parent


def jsonl(rows):
    return "".join(json.dumps(dict(inputs=p, expect=v) if v else dict(inputs=p),
                              separators=(",", ":")) + "\n" for _, p, v in rows)


def packed(values, widths):
    n = 0
    for name, width in widths.items():
        v = values[name]
        require(0 <= v < 1 << width, (name, v))
        n = (n << width) | v
    return n


def vectors(config, original):
    name = ("original/" if original else "") + config + ".vec"
    rows = suite(config, original=original, station=True)
    text = [f"{len(rows)//2}\n"]
    for (_, _, old), (t, p, after) in zip(rows[::2], rows[1::2], strict=True):
        low = packed(old, STATION) if old else 0
        text.append(f"{t} {packed(p, INPUTS):014x} {low:07x} {packed(after, STATION):07x}\n")
    return HERE / name, "".join(text)


def audit(config, original, rows):
    """Rebuild accepted, executed and returned tickets solely from observed pin events."""
    owner, addr = POLICY[config][:2]
    queue, pending = deque(), deque()
    issued, executions, denied, complete, cancelled = [], [], [], [], []
    blocked = Counter()
    delivered = []
    for (_, _, old), (t, p, _) in zip(rows[::2], rows[1::2], strict=True):
        if p["rst"]:
            if queue or pending:
                cancelled.append(dict(t=t, waiting=list(queue), remaining=len(pending)))
            queue.clear()
            pending.clear()
            continue
        if p["clk"] and p["req"]:
            if old["ready"]:
                allowed = (p["who"], p["addr"]) == (owner, addr)
                require(old["denied"] == int(not allowed), t)
                if allowed:
                    issued.append((t, p["tag"]))
                    queue.append(p["tag"])
                else:
                    denied.append((t, p["tag"]))
            else:
                blocked["request"] += 1
        if p["sense_clk"] and old["capture"]:
            tag = queue.popleft()
            executions.append((t, tag, p["temp"], p["volts"]))
            for channel, value in enumerate((p["temp"], p["volts"])):
                pending.append(("header", 128*channel + tag))
                if not original:
                    pending.append(("middle", value & 255))
                pending.append(("tail", (value & 255) if original else (value >> 8)))
        if p["clk"] and old["active"]:
            part, value = pending[0]
            require((old["payload"], old["tail"]) == (value, int(part == "tail")), (t, old))
            if not p["take"]:
                blocked[part] += 1
            else:
                pending.popleft()
                delivered.append(t)
                if part == "tail":
                    complete.append(t)
    size = 2 if original else 3
    require(not pending and not queue, (pending, queue))
    require([tag for _, tag in denied] == [62, 9, 10, 42], denied)
    require([tag for _, tag in issued] == [61, 17, 127, 0, 11, 12, 13], issued)
    require([row[1] for row in executions] == [61, 17, 127, 0, 12, 13], executions)
    require(cancelled == [dict(t=710, waiting=[11], remaining=0),
                          dict(t=800, waiting=[], remaining=2*size-1)], cancelled)
    require((blocked["middle"] or original) and blocked["tail"] and blocked["request"], blocked)
    require(len(delivered) == 10*size+1 and len(complete) == 10, delivered)
    require(delivered[:2*size] == [10+7*n for n in range(2*size)], delivered)
    return dict(events=len(rows), denied=denied, accepted=issued, executed=executions,
                blocked=blocked, reset=cancelled, tails=complete, bytes=len(delivered))


if __name__ == "__main__":
    for config in POLICY:
        for old in (True, False):
            path, text = vectors(config, old)
            path.write_text(text)
    (HERE / "short.jsonl").write_text(jsonl(suite("red")[:92]))

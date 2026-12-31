"""Schedule transfers by queue depth and UART reservations, independently of XUMI."""

from collections import deque
import json
from pathlib import Path

TOP = "RoundRobinTx"
HERE = Path(__file__).resolve().parents[2] / "examples"
SOURCES = (HERE / "round_robin" / "RoundRobinTx.xum", HERE / "round_robin" / "Grant.xum",
           HERE / "fifo2" / "next.xum", HERE / "uart" / "UartTx.xum")
INPUTS = dict(rst=1, valid_a=1, data_a=8, valid_b=1, data_b=8)
OUTPUTS = dict(ready_a=1, ready_b=1, offer=1, source_b=1, payload=8, sink_ready=1, tx=1)
PARAMS = {"DIV": 3}


class Link:
    def __init__(self, div):
        self.div = div
        self.queues = [deque(), deque()]
        self.reserved = deque()
        self.turn = 0
        self.locked = None
        self.serial = 1

    def observe(self, t):
        a, b = self.queues
        # An entry due to launch on this edge frees its slot for another grant.
        free = sum(start > t for start, _ in self.reserved) < 2
        if self.locked is not None:
            pick = self.locked
        elif a and b:
            pick = self.turn
        else:
            pick = int(bool(b))
        return dict(ready_a=int(len(a) < 2 or (pick == 0 and free)),
                    ready_b=int(len(b) < 2 or (pick == 1 and free)),
                    offer=int(bool(a or b)), source_b=pick,
                    payload=self.queues[pick][0] if a or b else 0,
                    sink_ready=int(free), tx=self.serial)

    def advance(self, t, inputs, before):
        if before["offer"]:
            pick = before["source_b"]
            self.locked = pick
            if before["sink_ready"]:
                byte = self.queues[pick].popleft()
                earliest = self.reserved[-1][0] + 10*self.div if self.reserved else t+1
                self.reserved.append((max(t+1, earliest), byte))
                self.turn = 1 - pick
                self.locked = None
        for name, queue in zip("ab", self.queues):
            if inputs["valid_"+name] and before["ready_"+name]:
                queue.append(inputs["data_"+name])
        if self.reserved and t >= self.reserved[0][0]:
            start, word = self.reserved[0]
            offset = t - start
            self.serial = ((word << 1 | 1 << 9) >> (offset // self.div)) & 1
            if offset == 10*self.div - 1:
                self.reserved.popleft()
        else:
            self.serial = 1


def vectors(div=3):
    """Two independent held offers, a late contender, an interrupted frame and a burst."""
    numbers = [0, 0]
    after = None
    for a_count, b_count, b_delay, interrupt in ((4, 4, 7, False), (16, 16, 0, True),
                                                 (64, 64, 0, False)):
        before = after
        link = Link(div)
        yield dict(rst=1, valid_a=0, valid_b=0, data_a=0, data_b=0), before, link.observe(1)
        left = [a_count, b_count]
        for t in range(1, 1500*div):
            before = link.observe(t)
            pins = {"rst": 0}
            for i, name in enumerate("ab"):
                valid = left[i] > 0 and (i == 0 or t > b_delay)
                pins["valid_"+name] = int(valid)
                pins["data_"+name] = ((i << 7) + numbers[i]) if valid else 0
                if valid and before["ready_"+name]:
                    left[i] -= 1
                    numbers[i] += 1
            link.advance(t, pins, before)
            after = link.observe(t+1)
            yield pins, before, after
            if interrupt and t == 2 + 5*div:  # Reset after exactly half a frame.
                break
            if not any(left) and not any(link.queues) and not link.reserved:
                break
        else:
            raise ValueError("link failed to drain")


def score(rows, div=3):
    """Reconstruct serial bytes from the pin alone and account for each accepted ID."""
    accepted, completed, dropped = [[], []], [[], []], [[], []]
    pending = [deque(), deque()]
    serial = deque()
    frame = []
    stalled = None
    held = [None, None]
    blocked = longest = simultaneous = alternations = 0
    last = None
    for n, (pins, before, after) in enumerate(rows, 1):
        if pins["rst"]:
            if n > 1 and frame and len(frame) != 5*div:
                raise ValueError(f"unexpected interruption at {n}")
            held = [None, None]
            for byte in serial:
                dropped[byte >> 7].append(byte)
            for i, queue in enumerate(pending):
                dropped[i].extend(queue)
                queue.clear()
            serial.clear()
            frame.clear()
            stalled = last = None
            blocked = 0
        else:
            grant = before["source_b"], before["payload"]
            if stalled and (not before["offer"] or grant != stalled):
                raise ValueError(f"unstable offer at {n}")
            stalled = grant if before["offer"] and not before["sink_ready"] else None
            blocked = blocked+1 if stalled else 0
            longest = max(longest, blocked)
            both = all(pending)
            if not both:
                last = None
            if before["offer"] and before["sink_ready"]:
                i, byte = grant
                if not pending[i] or pending[i].popleft() != byte:
                    raise ValueError(f"incorrect grant at {n}")
                if last == i:
                    raise ValueError(f"unfair grant at {n}")
                alternations += int(last is not None)
                last = i if both else None
                serial.append(byte)
                simultaneous += pins["valid_"+"ab"[i]] & before["ready_"+"ab"[i]]
            for i, name in enumerate("ab"):
                word = pins["data_" + name] if pins["valid_" + name] else None
                if held[i] is not None and word != held[i]:
                    raise ValueError(f"source {name} changed under backpressure at {n}")
                held[i] = word if not before["ready_" + name] else None
                if word is not None and before["ready_" + name]:
                    accepted[i].append(word)
                    pending[i].append(word)
            if any(len(q) > 2 for q in pending):
                raise ValueError(f"overflow at {n}")
        if frame or not after["tx"]:
            frame.append(after["tx"])
            if len(frame) == 10*div:
                bits = frame[::div]
                byte = sum(bit << i for i, bit in enumerate(bits[1:9]))
                if (bits[0] or not bits[9] or frame != [bit for bit in bits for _ in range(div)]
                        or not serial or serial.popleft() != byte):
                    raise ValueError(f"bad frame ending at {n}")
                completed[byte >> 7].append(byte)
                frame.clear()
    if frame or serial or any(pending):
        raise ValueError("unfinished transfers")
    for i in range(2):
        if [b for b in accepted[i] if b not in dropped[i]] != completed[i]:
            raise ValueError(f"missing or duplicated source {i} bytes")
    return dict(accepted=accepted, completed=completed, dropped=dropped, longest_stall=longest,
                simultaneous=simultaneous, alternations=alternations)


def stimulus(rows, checks=True):
    records = []
    for pins, before, after in rows:
        request = dict(inputs=pins)
        if checks:
            request["expect"] = after
            if before is not None:
                request["before"] = before
        records.append(json.dumps(request, separators=(",", ":")) + "\n")
    return "".join(records)


# Mutations affect the actual arbiter. Each expected failure is an after-edge
# discrepancy identified by one observable pin, even if other pins also change.
FAULTS = {
    "late_contender": ("!valid_a | prefer_b", "!valid_a | !prefer_b", 9, "source_b", 1),
    "ignored_backpressure": ("sink_ready & !choose_b", "!choose_b", 6, "offer", 0),
}

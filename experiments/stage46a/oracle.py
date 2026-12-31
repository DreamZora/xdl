"""Independent token queues. No Xumi parsing or clocked register equations."""

from collections import deque
from random import Random

from ..baselines import rle
from ..rle_fifo.oracle import audit, suite
from ..stage7c.oracle import schedule
from ..stage13.cases import Case

PARAMS = dict(
    XSyncFifo=[dict(W=1, D=1), dict(W=8, D=2), dict(W=17, D=5)],
    XSkid=[dict(W=1), dict(W=13)],
    XFork2=[dict(W=1), dict(W=11)],
    XJoin2=[dict(A=1, B=1), dict(A=5, B=12)],
    XDelay=[dict(W=1, N=1), dict(W=13, N=3)],
)


def ports(name, p):
    w = p.get("W")
    inputs = dict(clk=1, rst=1)
    if name in ("XJoin2", "SampleTap"):
        inputs.update(valid_a=1, data_a=p.get("A", 8), valid_b=1, data_b=p.get("B", 8))
        outputs = dict(ready_a=1, ready_b=1)
        if name == "SampleTap":
            inputs.update(ready_log=1, ready_sum=1)
            outputs.update(valid_log=1, data_log=16, valid_sum=1, data_sum=8)
        else:
            inputs.update(ready_out=1)
            outputs.update(valid_out=1, data_out=p["A"]+p["B"])
        return inputs, outputs
    inputs.update(valid_in=1, data_in=w)
    if name == "XFork2":
        inputs.update(ready_a=1, ready_b=1)
        outputs = dict(ready_in=1, valid_a=1, data_a=w, valid_b=1, data_b=w)
    elif name == "XDelay":
        inputs.update(advance=1)
        outputs = dict(valid_out=1, data_out=w)
    else:
        inputs.update(ready_out=1)
        outputs = dict(ready_in=1, valid_out=1, data_out=w)
        if name == "XSyncFifo":
            outputs["used"] = p["D"].bit_length()
    return inputs, outputs


def face(token, suffix="out"):
    return {"valid_" + suffix: int(token is not None), "data_" + suffix: token or 0}


def front(q):
    return q[0] if q else None


def transfer(q, valid, value, take):
    if valid:
        q.append(value)
    if take:
        q.popleft()


class Tokens:
    def __init__(self, name, params):
        self.name, self.p = name, params
        self.a, self.b, self.queue = deque(), deque(), deque()
        self.log, self.sums = deque(), deque()
        self.delay = deque([None] * params.get("N", 2))

    def sample(self, x, edge=False):
        if self.name == "SampleTap":
            return self.tap(x, edge)
        if self.name == "XJoin2":
            valid = bool(self.a and self.b)
            pair = (self.a[0] << self.p["B"]) + self.b[0] if valid else None
            pop = valid and x["ready_out"]
            out = face(pair)
            for key, q in (("a", self.a), ("b", self.b)):
                ready = not q or pop
                out["ready_"+key] = int(ready)
                if edge:
                    transfer(q, ready and x["valid_"+key], x["data_"+key], pop)
            return out

        offered = x["data_in"] if x["valid_in"] else None
        if self.name == "XDelay":
            out = face(self.delay[0])
            if edge and x["advance"]:
                transfer(self.delay, True, offered, True)
            return out

        if self.name == "XFork2":
            ready = (not self.a or x["ready_a"]) and (not self.b or x["ready_b"])
            out = dict(ready_in=int(ready), **face(front(self.a), "a"), **face(front(self.b), "b"))
            if edge:
                for key, q in (("a", self.a), ("b", self.b)):
                    transfer(q, ready and offered is not None, offered, bool(q and x["ready_"+key]))
            return out

        bypass = self.name == "XSkid"
        ready = not self.queue if bypass else len(self.queue) < self.p["D"] or x["ready_out"]
        word = offered if bypass and not self.queue else front(self.queue)
        out = dict(ready_in=int(ready), **face(word))
        if not bypass:
            out["used"] = len(self.queue)
        if edge:
            transfer(self.queue, ready and offered is not None, offered,
                     word is not None and x["ready_out"])
        return out

    def tap(self, x, edge):
        # Account for all accepted bytes, independent of skid bypass or capture.
        # Channel A has room for two, but cannot replace the second on a pop.
        advance = self.delay[0] is None or x["ready_sum"]
        accepts = (not self.log or x["ready_log"]) and (not self.sums or advance)
        move = bool(self.queue and accepts)
        release = bool(self.a and self.b and (len(self.queue) < 3 or move))
        out = dict(ready_a=int(len(self.a) < 2), ready_b=int(not self.b or release),
                   **face(front(self.log), "log"), **face(self.delay[0], "sum"))
        if edge:
            if advance:
                transfer(self.delay, True, front(self.sums), True)
                self.sums.clear()
            if self.log and x["ready_log"]:
                self.log.popleft()
            if move:
                a, b = self.queue.popleft()
                self.log.append(a*256+b)
                self.sums.append((a+b) % 256)
            if release:
                self.queue.append((self.a.popleft(), self.b.popleft()))
            for side, q in (("a", self.a), ("b", self.b)):
                if x["valid_"+side] and out["ready_"+side]:
                    q.append(x["data_"+side])
        return out


def stream(name, params):
    inputs, outputs = ports(name, params)
    held, rows = {}, []
    model = Tokens(name, params)
    rng = Random(4601)
    for t in range(400):
        x = dict(rst=int(t in (0, 19, 103, 257, 389)))
        for pin in inputs:
            if pin.startswith("ready_") or pin == "advance":
                if t < 4:
                    x[pin] = int(t == 3 or (t == 2 and pin == "ready_a") or (t == 1 and pin == "advance"))
                elif t < 22:
                    x[pin] = int(t < 12)
                else:
                    x[pin] = int(t >= 380 or rng.randrange(4) != 0)
        for pin, width in inputs.items():
            if not pin.startswith("data_"):
                continue
            side = pin[5:]
            if t < 22:
                send = t != 0 and (side != "b" or t >= 3)
            else:
                send = (t < 380 and rng.randrange(3) != 0) or 390 <= t < 395
            x["valid_"+side] = int(side in held or send)
            x[pin] = held.get(side, 1 if t == 1 else rng.getrandbits(width))
        before = model.sample(x)
        if x["rst"]:
            model = Tokens(name, params)
            held.clear()
        else:
            model.sample(x, edge=True)
            for pin in inputs:
                if pin.startswith("data_"):
                    side = pin[5:]
                    if x["valid_"+side] and not before.get("ready_"+side, 1):
                        held[side] = x[pin]
                    else:
                        held.pop(side, None)
        rows.append((x, model.sample(x), before))
    return Case(name, params, inputs, outputs, rows)


def uart():
    outputs = dict(ready_in=1, tx=1)
    rows, counts = [], {}
    for name in ("burst", "reset"):
        case = schedule(name, 3)
        counts[name] = case.counts
        for x, observed in zip(case.inputs, case.expected, strict=True):
            ready, tx, after_ready, after_tx = observed
            if ready is None:
                before = rows[-1][1] if rows else dict.fromkeys(outputs, 0)
            else:
                before = dict(ready_in=ready, tx=tx)
            rows.append((x, dict(ready_in=after_ready, tx=after_tx), before))
    return Case("UartTx", {}, dict(clk=1, rst=1, valid_in=1, data_in=8), outputs, rows), counts


def encoder():
    rows, _ = suite(3)
    counts = audit(rows, 3)
    return Case("BufferedRle", {}, dict(clk=1, **rle.INPUTS), rle.OUTPUTS, rows), counts

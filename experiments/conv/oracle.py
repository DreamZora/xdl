"""Schedule audited products by accepted transactions and absolute deadlines."""
from collections import deque
from random import Random

from .feed import beats
from .feed.audit import audit
from .reference import fixtures


def pack(items, width):
    mask = (1 << width) - 1
    return sum((v & mask) << (i * width) for i, v in enumerate(items))


def matrix(tile):
    return pack((v for row in tile for v in row), 8)


class Schedule:
    """No RAM or FSM simulation. Count completely received groups of 4,4,...,3."""

    def __init__(self, case):
        self.log = audit(case, beats(case))
        self.jobs = self.log["starts"]
        self.received = self.launched = self.committed = self.edge = 0
        self.deadline = None
        self.pending = deque()
        self.done = False

    def observe(self, pins):
        groups, k = divmod(self.received, 27)
        loaded = 7 * groups + k // 4
        count = loaded - self.launched
        if not 0 <= count <= 2:
            raise ValueError(f"impossible occupancy {count}")
        final = self.committed % 7 == 6
        launch = int(self.deadline is None and count > 0 and (not final or not self.pending))
        ready = int(groups < 18 and (count < 2 or launch))
        product = self.jobs[self.committed] if self.committed < 126 else None
        retire = int(self.edge == self.deadline)
        word = self.pending[0] if self.pending else None
        return dict(
            ready_in=ready, valid_out=int(bool(word)),
            out_addr=word["dest"] if word else 0,
            out_sum=word["value"] & 0xffffffff if word else 0,
            out_value=word["q"] & 255 if word else 0,
            last=int(bool(word) and word["dest"] == 174), finished=int(self.done),
            wr_mask=1 << (k % 4) if pins["valid_in"] and ready else 0,
            rd_mask=(1 << product["banks"]) - 1 if launch else 0,
            wr_slot=loaded % 2, rd_slot=self.launched % 2, used=count,
            launch=launch, raw_done=int(self.deadline == self.edge + 1),
            commit=retire, publish=int(final and retire), tag=self.committed,
            a_tile=matrix(product["a"]) if launch else 0,
            b_tile=matrix(product["b"]) if launch else 0,
            partial=pack(product["cumulative"], 32) if retire else 0)

    def tick(self, pins, before):
        if before["valid_out"] and pins["ready_out"]:
            self.done = self.pending.popleft()["dest"] == 174
        if before["wr_mask"]:
            self.received += 1
        if before["launch"]:
            self.deadline = self.edge + 16
            self.launched += 1
        if before["commit"]:
            if before["publish"]:
                if self.pending:
                    raise ValueError("overwriting the previous result")
                tile = self.jobs[self.committed]
                self.pending.extend(w for w in self.log["writes"]
                                    if (w["mb"], w["nb"]) == (tile["mb"], tile["nb"]))
            self.deadline = None
            self.committed += 1
        self.edge += 1


def layer(state, stalled):
    """Exercise full-slot replacement, blocked publication and a stalled last cell."""
    rng = Random(2309)
    offer = False
    first_stall = 153 if stalled else 0
    last_stall = 9 if stalled else 0
    for _ in range(5000):
        item = state.received
        if item < 486:
            offer = offer or not stalled or rng.randrange(4) != 0
            beat = state.log["loads"][item]
            a, b = beat["a"], beat["b"]
        else:
            # An extra offer after the last input must never be accepted.
            offer, a, b = True, 0xdeadbeef, 0x13572468
        ready = True
        if stalled and state.pending:
            if first_stall:
                first_stall -= 1
                ready = False
            elif state.pending[0]["dest"] == 174 and last_stall:
                last_stall -= 1
                ready = False
            else:
                ready = rng.randrange(4) != 0
        pins = dict(rst=0, valid_in=int(offer), a_in=a, b_in=b, ready_out=int(ready))
        before = state.observe(pins)
        state.tick(pins, before)
        if before["wr_mask"]:
            offer = False
        yield dict(inputs=pins, before=before, after=state.observe(pins))
        if state.done:
            if not (state.committed == state.launched == 126 and state.received == 486):
                raise ValueError("premature finish")
            for _ in range(3):
                quiet = state.observe(pins)
                yield dict(inputs=pins, before=quiet, after=quiet)
            return
    raise ValueError("layer did not complete")


def corpus(quick=False):
    """Reset in the middle of a calculation and while the first word is blocked."""
    mixed, probe, limits = fixtures()
    cases = [(mixed, True, None)] if quick else [
        (probe, False, "computing"), (limits, True, "blocked"),
        (mixed, True, None), (probe, False, None), (limits, True, None)]
    rows, sections = [], []
    state = None
    for case, stalled, cancel in cases:
        start = len(rows)
        pins = dict(rst=1, valid_in=0, a_in=0, b_in=0, ready_out=0)
        before = state.observe(pins) if state else None
        state = Schedule(case)
        rows.append(dict(inputs=pins, before=before, after=state.observe(pins)))
        for row in layer(state, stalled):
            rows.append(row)
            if cancel == "computing" and row["after"]["raw_done"]:
                break
            if cancel == "blocked" and row["before"]["valid_out"] and not row["inputs"]["ready_out"]:
                break
        if bool(cancel) == state.done:
            raise ValueError(f"invalid reset coverage for {case.name}")
        sections.append((case, start, len(rows), cancel))
    return rows, sections

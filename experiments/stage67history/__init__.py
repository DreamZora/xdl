"""Two indistinguishable Toggle histories, with a ledger outside the recovering link."""
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from xumi_tools.coverage import require

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "examples/stage61/Toggle.xum"
INPUTS = ("tx_clk", "rx_clk", "tx_rst", "rx_rst", "offer", "take")
OUTPUTS = ("ready", "pending")
STATE = ("req", "xumi$arrived$meta", "arrived", "ack", "xumi$confirmed$meta", "confirmed")
CLOCKS = ("tx", "rx", "rx", "rx", "tx", "tx")
NUMBERS = (1, 2, 8, 9)


@dataclass(frozen=True)
class Trial:
    number: int
    delivered: int
    sampled: bool = False
    probe: tuple | None = None

    def slots(self):
        # (TX edge, RX edge, TX reset, RX reset, offer, take).
        yield (1, 1, 1, 1, 0, 0)
        for item in range(1, self.number + 1):
            yield (1, 0, 0, 0, 1, 0)
            yield (0, 1, 0, 0, 0, 0)
            yield (0, 1, 0, 0, 0, 0)
            if item < self.number:
                yield (0, 1, 0, 0, 0, 1)
                yield (1, 0, 0, 0, 0, 0)
                yield (1, 0, 0, 0, 0, 0)
        # Only this one take decision differs between the histories.
        yield (0, 1, 0, 0, 0, self.delivered)
        if self.sampled:
            yield (1, 0, 0, 0, 0, 0)
        yield (0, 1, 0, 1, 0, 0)
        if self.probe is not None:
            yield self.probe
        else:
            for _ in range(6):
                yield (1, 1, 0, 0, 0, 1)

    def events(self):
        for tx, rx, *data in self.slots():
            for clocks in ((0, 0), (tx, rx), (tx, rx), (0, 0)):
                yield dict(zip(INPUTS, (*clocks, *data), strict=True))


def trials():
    for number in NUMBERS:
        for sample in (False, True):
            for delivered in (0, 1):
                yield Trial(number, delivered, sample)
    for number in (1, 2):
        for probe in product((0, 1), repeat=len(INPUTS)):
            for delivered in (0, 1):
                yield Trial(number, delivered, probe=probe)


def account(rows, levels):
    """Count the old visible handshake at each real edge, not the new pending level."""
    accepted = effects = 0
    previous = None
    for index, (row, pins) in enumerate(zip(rows, levels, strict=True)):
        if previous:
            ready, pending = levels[index-1]
            if row["tx_clk"] and not previous["tx_clk"] and not row["tx_rst"] and row["offer"]:
                require(ready in "01", "unknown acceptance")
                accepted += int(ready)
            if row["rx_clk"] and not previous["rx_clk"] and not row["rx_rst"] and row["take"]:
                require(pending in "01", "unknown delivery")
                effects += int(pending)
        yield accepted, effects
        previous = row


def witness(trial, samples):
    """Check independently known phase, ledger and synchronization milestones."""
    number = trial.number
    phase, old = number & 1, (number-1) & 1
    split = 4*(1+(number-1)*6+3) + 1
    recovery = split + 4*(1+trial.sampled) + 2
    before = samples[split-1]
    require(before == ("01", str(phase)*3 + str(old)*3, number, number-1), "not pending at split")
    done = number - 1 + trial.delivered
    require(samples[split] == (f"0{1-trial.delivered}",
            str(phase)*3 + str(done & 1) + str(old)*2, number, done), "wrong pre-loss effect")
    meta = (done & 1) if trial.sampled else old
    state = f"{phase}000{meta}{old}"
    require(samples[recovery] == ("00", state, number, done), "wrong recovery state")
    tail = samples[recovery+1:]
    if trial.probe is not None:
        require(len(tail) == 4, "incomplete probe")
    else:
        require(len(tail) == 24, "incomplete drain")
        for step in range(6):
            ready = int(trial.sampled and trial.delivered) if not step else int(step >= 4 or not phase)
            pending = int(step == 1 and phase)
            total = done + int(step >= 2 and phase)
            pins, _, accepted, effects = tail[4*step+1]
            require((pins, accepted, effects) == (f"{ready}{pending}", number, total),
                    f"unexpected suffix {trial} step {step+1}")
        require(tail[-1][1] == str(phase)*6, "not drained")
    return recovery, state, done, tail


def compare(left, right, sampled):
    """Check state collision and compare the suffix without the observer's counters."""
    event, state, effects, tail = left
    event2, state2, effects2, tail2 = right
    require(event == event2 and effects2 == effects+1, "missing effect difference")
    if sampled:
        require(state[:4] == state2[:4] and state[5] == state2[5] and state[4] != state2[4]
                and tail[1][0] != tail2[1][0], "lost distinguishing sampled bit")
    else:
        require(state == state2, "distinguishable histories")
        for a, b in zip(tail, tail2, strict=True):
            require(a[:3] == b[:3] and b[3] == a[3]+1, "unequal suffix")
    return dict(recovery_event=event+1, state=[state, state2], effects=[effects, effects2],
                first_ready=[int(tail[1][0][0]), int(tail2[1][0][0])],
                final_effects=[tail[-1][3], tail2[-1][3]])


def check_prefix(trial, left, right, recovery):
    """No local TX record of inputs, ready, or sampled state can recover this bit."""
    blocked = Trial(trial.number, 0, trial.sampled, trial.probe)
    start = 4*(1+(trial.number-1)*6+3)
    for index, (a, b) in enumerate(zip(blocked.events(), trial.events(), strict=True)):
        if start <= index < start+4:
            require(dict(a, take=1) == b and not a["take"], "not a single take decision")
        else:
            require(a == b, "unintended input difference")
    # Independent trials share a simulation, so compare only from the first
    # joint reset edge. The low setup event before it may still reflect a prior trial.
    for i in range(1, recovery+1):
        pins, state, accepted, _ = left[i]
        pins2, state2, accepted2, _ = right[i]
        require(accepted == accepted2 and pins[0] == pins2[0], "sender saw a different port")
        if not trial.sampled:
            require(state[0]+state[4:] == state2[0]+state2[4:], "sender retained evidence")
        if i < start or i >= recovery-2:
            require(pins == pins2, "port mismatch outside loss window")

"""Paper tape reference: pending (ticket, pattern) pairs and punched columns."""
from collections import deque
from typing import NamedTuple


class Contract(NamedTuple):
    capacity: int
    bypass: bool
    replace_full: bool


BUFFERS = {
    "skid": Contract(1, True, False),
    "cut_ready": Contract(2, False, False),
    "fifo": Contract(5, False, True),
    "sync_fifo": Contract(5, False, True),
}


def perforate(pattern):
    """The eighth track makes each column's hole count odd."""
    return pattern + (128 if pattern.bit_count() % 2 == 0 else 0)


class Tape:
    def __init__(self, stage, fault=None):
        self.contract = BUFFERS[stage]
        self.fault = fault
        self.pending = deque()
        self.columns = []
        self.advanced = False

    def edge(self, inputs, first=False):
        item = (inputs["ticket"], inputs["pattern"]) if inputs["offer"] else None
        enabled = inputs["permit"] and not inputs["jam"]
        drain = inputs["permit"] if self.fault == "drop_on_jam" else enabled
        punch = inputs["permit"] if self.fault == "double_punch" else enabled

        def pins():
            ready = (len(self.pending) < self.contract.capacity or
                     (self.contract.replace_full and drain))
            if self.fault == "early_ack" and inputs["jam"]:
                ready = True
            head = self.pending[0] if self.pending else item if self.contract.bypass else None
            tag, holes = self.columns[-1] if self.columns else (0, 0)
            outputs = dict(ready=int(ready), waiting=int(head is not None),
                           head_word=head[0] * 128 + head[1] if head else 0,
                           advance=int(self.advanced), last_ticket=tag, punches=holes,
                           position=len(self.columns) % 64)
            if self.fault == "live_preview" and enabled and item and head:
                outputs["head_word"] = item[0] * 128 + item[1]
            if self.contract.replace_full:
                outputs["used"] = len(self.pending)
            return outputs

        row = dict(inputs=inputs)
        if not first:
            row["before"] = pins()
        if inputs["rst"]:
            self.pending.clear()
            self.columns.clear()
            self.advanced = False
        else:
            # Use the old head even when the incoming word replaces it. An
            # empty bypass is a real delivery without a retained queue entry.
            waiting = row["before"]["waiting"]
            if item and row["before"]["ready"]:
                self.pending.append(item)
            self.advanced = waiting and punch
            if self.advanced:
                ticket, pattern = self.pending[0]
                if self.fault == "wrong_ticket":
                    ticket = inputs["ticket"]
                self.columns.append((ticket, perforate(pattern)))
            if waiting and drain:
                self.pending.popleft()
        row["expect"] = pins()
        return row


def workload(stage):
    """The producer keeps a rejected word, including its ticket, until reset."""
    model = Tape(stage)
    rows = []

    def edge(job=None, permit=1, jam=0, rst=0):
        # Even invalid inputs change: a direct data leak must be observable.
        ticket, pattern = job or (1023 - len(rows), (len(rows) * 11 + 1) % 128)
        inputs = dict(rst=rst, offer=int(job is not None), ticket=ticket,
                      pattern=pattern, permit=permit, jam=jam)
        row = model.edge(inputs, first=not rows)
        rows.append(row)
        return not rst and row["before"]["ready"]

    edge(rst=1)
    edge((701, 85))
    edge()
    # A jam, then uninterrupted service. Repeated patterns have distinct tickets.
    index = 0
    for tick in range(48):
        if index == 18:
            break
        if edge((800 + index, index // 2), jam=int(tick < 8)):
            index += 1
    if index != 18:
        raise ValueError("burst not accepted")
    for _ in range(6):
        edge()

    # Reset when full, colliding with a held request and an open feed gate.
    index = 0
    for _ in range(7):
        if edge((900 + index, 127 - index), permit=0):
            index += 1
    edge((900 + index, 127 - index), rst=1)
    edge()

    # Sweep all hole patterns, with independent source and feed interruptions.
    index = 0
    for tick in range(512):
        if index == 128:
            break
        if index % 9 == 0 and (not rows[-1]["inputs"]["offer"] or
                               rows[-1]["before"]["ready"]) and tick % 2 == 0:
            edge(permit=0)
        job = ((index * 37 + 51) % 512, (index * 29 + 3) % 128)
        if edge(job, permit=int(tick % 5 != 2), jam=int(tick % 7 in (3, 4))):
            index += 1
    for _ in range(6):
        edge()
    if index != 128 or model.pending:
        raise ValueError("incomplete sweep or drain")
    return rows


def first_difference(stage, rows, fault):
    """Replay the identical good-run inputs; stop at the first observable error."""
    bad = Tape(stage, fault)
    for sample, row in enumerate(rows, 1):
        changed = bad.edge(row["inputs"], first=sample == 1)
        for phase in ("before", "expect"):
            for port, expected in row.get(phase, {}).items():
                actual = changed[phase][port]
                if expected != actual:
                    return dict(sample=sample, phase="before" if phase == "before" else "after",
                                signal=port, expected=expected, actual=actual)
    raise ValueError(f"silent fault: {stage} {fault}")

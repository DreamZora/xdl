"""Independent telemetry reference: transfer ordinals and queued byte strings."""

from collections import Counter, deque
from typing import NamedTuple


class _Record(NamedTuple):
    ordinal: int
    data: int
    prior: int
    encoded: tuple[int, ...]


def _payload(source, ordinal):
    # The first two pairs exercise interruptions after an escape prefix.
    if ordinal <= 2:
        return 0x7e - source
    if ordinal <= 384:
        return 0x40 + source  # >256 uninterrupted visits after cold restart
    return (ordinal * 17 + 83 * source) % 256


class _Source:
    def __init__(self, index, bins, depth, tag_bits, extra):
        self.index = index
        self.depth = depth
        self.bins = bins
        self.modulus = 1 << tag_bits
        self.escape = (0x7d, 0x7e, 0x11) if extra else (0x7d, 0x7e)
        self.counts = Counter()
        self.written = set()
        self.observed = set()
        self.offering = True
        self.restart()

    def restart(self):
        self.edges = self.pushed = self.popped = 0
        self.histogram = [0] * self.bins
        self.queue = deque()
        # None denotes an endpoint still in reset at the sample instant.
        self.credits = deque([None, None], maxlen=2)
        self.arrivals = deque([None, None], maxlen=2)

    def ready(self, clear):
        read = self.credits[0]
        return int(not clear and read is not None and self.pushed - read < self.depth)

    def visible(self):
        written = self.arrivals[0]
        return written is not None and written > self.popped

    def sample(self, edge, tx_edge, tx_edges):
        # Sample before either domain changes its ordinal or release state.
        if edge and self.edges >= 2:
            self.credits.append(self.popped if tx_edges >= 2 else None)
        if tx_edge and tx_edges >= 2:
            self.arrivals.append(self.pushed if self.edges >= 2 else None)
        self.edges += edge

    def offer(self):
        ordinal = self.counts["accepted"] + 1
        return int(self.offering), ordinal % 65536, _payload(self.index, ordinal)

    def step(self, clear, ready, data, draining):
        if clear:
            self.histogram = [0] * self.bins
            self.counts["clears"] += 1
        elif self.offering and ready:
            if len(self.queue) >= self.depth:
                raise ValueError("accept while physically full")
            bucket = data % self.bins
            prior = self.histogram[bucket] % self.modulus
            self.written.add(bucket)
            self.histogram[bucket] += 1
            self.pushed += 1
            self.counts["accepted"] += 1
            encoded = (0x7d, data ^ 0x20) if data in self.escape else (data,)
            self.queue.append(_Record(self.counts["accepted"], data, prior, encoded))
            self.offering = not draining
        elif self.offering and len(self.queue) == self.depth:
            self.counts["full_blocks"] += 1

    def resolve(self, item, outcome):
        if item.ordinal != self.counts["delivered"] + self.counts["cancelled"] + 1:
            raise ValueError("source sequence gap or duplicate")
        self.counts[outcome] += 1
        if outcome == "delivered":
            self.observed.add(item.data % self.bins)
            self.counts["prior_max"] = max(self.counts["prior_max"], item.prior)
            self.counts["delivered_11"] += int(item.data == 0x11)

    def report(self):
        c = self.counts
        if c["accepted"] != c["cancelled"] + c["delivered"] or self.queue:
            raise ValueError("source did not drain")
        return dict(c, bins_written=len(self.written), bins_observed=len(self.observed))


def _schedule(t, draining):
    """Return A/B rising edges, TX falling edge, and TX readiness."""
    if draining:
        return 1, 1, 1, 1
    if t < 20:
        return 1, 1, 1, int(t not in (9, 12))
    # Fill both FIFOs with TX stopped, then finish A's suffix, accept B's
    # prefix, and assert cold reset at t=48 without any clock edge.
    if t < 44:
        return int(t != 43), int(t != 42), 0, 1
    if t < 49:
        return 0, 0, int(t != 48), 1
    if t < 65:
        return 1, 1, 0, 1
    if t < 2048:
        return 1, 1, 1, 1
    phase = t % 1024
    a = phase >= 48 and t % 3 != 0
    b = not 48 <= phase < 96 and t % 5 < 3
    tx = phase < 960 and (phase >= 256 or t % 2 == 0)
    return int(a), int(b), int(tx), int(t % 19 >= 2)


def generate(bins, depth, rounds, *, extra=False, tag_bits=8, stats=None):
    """Yield (inputs, outputs) before, at and after each atomic group of edges."""
    a, b = sources = [_Source(i, bins, depth, tag_bits, extra) for i in range(2)]
    counts = Counter()
    tx_edges = priority = sent = 0
    current = None
    position = 0

    def outputs():
        out = dict(ready_a=a.ready(clear_a), ready_b=b.ready(clear_b),
                   valid_tx=0, source_tx=0, last_tx=0, data_tx=0,
                   seq_tx=0, prior_tx=0, sent_tx=sent)
        if current is not None and not clear_tx:
            owner, item = current
            out.update(valid_tx=1, source_tx=owner.index, seq_tx=item.ordinal % 65536,
                       prior_tx=item.prior, data_tx=item.encoded[position],
                       last_tx=int(position + 1 == len(item.encoded)))
        return out

    for t in range(rounds):
        # Honor both outstanding offers even on entry to drain. Each record
        # needs at most three TX edges (fetch, prefix, suffix).
        draining = t >= rounds - (6 * depth + 24)
        ea, eb, et, ready = _schedule(t, draining)
        rst_n = int(t not in (0, 48))
        clear_a = int(t in (42, 3077, 3127))
        clear_b = int(t in (43, 3076, 3126))
        clear_tx = int(t in (11, 16, 33, 44, 3379))
        va, sa, da = a.offer()
        vb, sb, db = b.offer()
        pins = dict(clk_a=0, clk_b=0, clk_tx=1, rst_n=rst_n,
                    clear_a=clear_a, clear_b=clear_b, clear_tx=clear_tx,
                    valid_a=va, valid_b=vb, seq_a=sa, seq_b=sb, data_a=da, data_b=db,
                    ready_tx=ready)
        if not rst_n:
            if current is not None:
                owner, item = current
                owner.resolve(item, "cancelled")
                counts["cancelled_after_prefix"] += int(position > 0)
            for src in sources:
                for item in src.queue:
                    src.resolve(item, "cancelled")
                src.restart()
            tx_edges = priority = position = sent = 0
            current = None

        before = outputs()
        yield pins, before
        if rst_n:
            counts["simultaneous"] += ea & eb & et
            counts["clear_with_peer_stopped"] += int(
                (ea and clear_a and not eb) or (eb and clear_b and not ea))
            available = (a.visible(), b.visible())
            a.sample(ea, et, tx_edges)
            b.sample(eb, et, tx_edges)
            if ea:
                a.step(clear_a, before["ready_a"], da, draining)
            if eb:
                b.step(clear_b, before["ready_b"], db, draining)

            if et and tx_edges >= 2:
                if clear_tx:
                    counts["clears_tx"] += 1
                    counts["clear_after_prefix"] += int(position > 0)
                    sent = 0
                elif current is None:
                    if any(available):
                        selected = priority if available[priority] else 1 - priority
                        owner = sources[selected]
                        current = owner, owner.queue.popleft()
                        owner.popped += 1
                        priority = 1 - selected
                        owner.counts["wins_contested"] += int(all(available))
                    else:
                        counts["empty_polls"] += 1
                elif not ready:
                    counts["stalls"] += 1
                    counts["stalled_after_prefix"] += int(position > 0)
                else:
                    owner, item = current
                    counts["bytes"] += 1
                    position += 1
                    if position == len(item.encoded):
                        owner.resolve(item, "delivered")
                        sent = (sent + 1) % 65536
                        counts["sent_wraps"] += int(sent == 0)
                        position = 0
                        current = None
                    else:
                        counts["prefixes"] += 1
            tx_edges += et
        after = outputs()
        yield pins | dict(clk_a=ea, clk_b=eb, clk_tx=1 - et), after
        yield pins, after

    if current is not None:
        raise ValueError("unfinished transmission")
    report = dict(counts, rounds=rounds, events=3 * rounds)
    for name, src in zip("ab", sources):
        report.update({f"{key}_{name}": value for key, value in src.report().items()})
    if stats is not None:
        stats.update(report)

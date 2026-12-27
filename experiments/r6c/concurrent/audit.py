"""Reconstruct transfers only from sampled pins, independently of scheduling ticks."""
from collections import Counter, defaultdict
from hashlib import sha256

from .. import protocol
from ..bytespec import BASE, copy
from . import Origin
from .jobs import IMAGE, JOBS, word


def expect(n, key, required, actual):
    if actual != required:
        raise ValueError(f"sample {n} {key}: expected {required}, observed {actual}")


def enabled(pins, channel):
    return pins[channel+"valid"] and pins[channel+"ready"]


class Ledger:
    """AW and W are independent streams. Join by ordinal, never by arrival time."""

    def __init__(self, ids, memory, job, start, coverage):
        self.job, self.ids, self.start = job, ids, start
        self.segments = job.segments()
        self.memory, self.initial = memory, bytes(memory)
        self.stats = coverage
        self.ar, self.aw, self.w = 0, 0, 0
        self.beats = Counter()
        self.rdone, self.bdone = set(), set()
        self.words = defaultdict(list)
        self.applied = Counter()
        self.landed = []
        self.last_r = None

    def address(self, n, p, channel, index):
        if index >= len(self.segments):
            raise ValueError(f"sample {n} extra {channel}")
        source, target, count = self.segments[index]
        expect(n, channel+"addr", source if channel == "ar" else target, p[channel+"addr"])
        expect(n, channel+"id", index % self.ids, p[channel+"id"])
        expect(n, channel+"len", (count-1)//4, p[channel+"len"])

    def write(self, n, p):
        index = self.w
        src, _, size = self.segments[index]
        beat = len(self.words[index])
        valid = min(4, size-4*beat)
        expect(n, "wstrb", (1 << valid)-1, p["wstrb"])
        expect(n, "wlast", int(beat*4+valid == size), p["wlast"])
        # Read the actual byte lanes even when W is accepted before AW.
        chunk = p["wdata"].to_bytes(4, "little")[:valid]
        pos = src-BASE+4*beat
        expect(n, "wdata", self.initial[pos:pos+valid], chunk)
        self.words[index].append(chunk)
        self.w += p["wlast"]
        self.stats["second_w_before_first_aw"] += int(index % 2 == 1 and self.aw < index)

    def apply(self, n, index):
        if index >= self.aw:
            return
        target = self.segments[index][1]
        while self.applied[index] < len(self.words[index]):
            beat = self.applied[index]
            chunk = self.words[index][beat]
            pos = target-BASE+beat*4
            self.memory[pos:pos+len(chunk)] = chunk
            self.landed.append((n, pos, chunk.hex()))
            self.applied[index] += 1

    def response(self, n, pins, channel, origin):
        read = channel == "r"
        done = self.rdone if read else self.bdone
        issued = self.ar if read else min(self.aw, self.w)
        pending = [i for i in range(issued) if i not in done]
        eligible = [i for i in pending if i % self.ids == pins[channel+"id"]]
        if not eligible:
            raise ValueError(f"sample {n} {channel}id: no owner")
        index = eligible[0]
        beat = self.beats[index] if read else 0
        if origin is not None:
            expect(n, channel+"_owner", Origin(self.job.name, index, beat), origin)
        if read:
            src, _, count = self.segments[index]
            expect(n, "rdata", word(self.initial, src+4*beat), pins["rdata"])
            expect(n, "rresp", 2 if self.job.read_error == (index, beat) else 0, pins["rresp"])
            self.stats["interleaved_r_switches"] += int(
                self.last_r is not None and self.last_r not in done and self.last_r != index)
            self.last_r = index
            self.beats[index] += 1
            expect(n, "rlast", int(4*(beat+1) >= count), pins["rlast"])
            if not pins["rlast"]:
                return False
            done.add(index)
            return self.job.read_error is not None and len(done) == self.stop()
        expect(n, "bresp", 3 if self.job.write_error == index else 0, pins["bresp"])
        self.stats["reverse_b"] += int(index != pending[0])
        done.add(index)
        return len(done) == self.stop()

    def stop(self):
        failed = self.job.read_error[0] if self.job.read_error else self.job.write_error
        if failed is None:
            return len(self.segments)
        return min(len(self.segments), (failed//2+1)*2)

    def observe(self, n, p, tag):
        r, b, ar, aw, w = (enabled(p, ch) for ch in ("r", "b", "ar", "aw", "w"))
        self.stats["ar_with_rlast"] += int(ar and r and p["rlast"])
        self.stats["aw_w_b"] += int(aw and w and b)
        # Compute reply ownership from older accepted requests only.
        terminal = False
        if r or b:
            terminal = self.response(n, p, "r" if r else "b", tag)
        if ar:
            self.address(n, p, "ar", self.ar)
            expect(n, "prior_batches", self.ar//2*2, len(self.bdone))
            self.ar += 1
        if aw or w:
            expect(n, "read_before_write", min(len(self.segments), (len(self.bdone)//2+1)*2),
                   len(self.rdone))
            affected = set()
            if w:
                affected.add(self.w)
                self.write(n, p)
            if aw:
                self.address(n, p, "aw", self.aw)
                affected.add(self.aw)
                self.aw += 1
            for index in sorted(affected):
                self.apply(n, index)
        return terminal

    def finish(self, n, cancelled):
        job = self.job
        expect(n, "cancel", bool(job.cancel), cancelled)
        src, dst, total = job.command()
        if cancelled:
            # Hand-fixed reset cuts, independent of captured transfers.
            length = dict(read=0, unaddressed=0, partial=8, response=32)[job.cancel]
        else:
            stop = self.stop()
            writes = stop if not job.read_error else job.read_error[0]//2*2
            expect(n, "read_count", (stop, stop), (self.ar, len(self.rdone)))
            expect(n, "write_count", (writes, writes, writes), (self.aw, self.w, len(self.bdone)))
            length = sum(item[2] for item in self.segments[:writes]) if job.fails else total
        expected = copy(self.initial, src, dst, length) if length else self.initial
        # Equal old and new bytes must still have exactly one physical write.
        written = [pos+i for _, pos, data in self.landed for i in range(len(data)//2)]
        expect(n, "written_once", list(range(dst-BASE, dst-BASE+length)), written)
        if self.memory != expected:
            i = next(k for k, b in enumerate(self.memory) if b != expected[k])
            expect(n, f"memory[{BASE+i:#x}]", expected[i], self.memory[i])
        return dict(start=self.start, end=n, bytes=length, writes=len(self.landed),
                    outcome="cancelled" if cancelled else "error" if job.fails else "done",
                    image=sha256(expected).hexdigest(),
                    events=sha256(str(self.landed).encode()).hexdigest())


def audit(rows, ids, origins=None):
    summary = protocol.check(rows, depth=2, ids=ids)
    if origins is not None and len(rows) != len(origins):
        raise ValueError("missing target history")
    stats, results = Counter(), {}
    memory = bytearray(IMAGE)
    active, terminal = None, (0, 0)
    for n, (pins, after, before) in enumerate(rows, 1):
        if pins["rst"]:
            if active is not None:
                results[active.job.name] = active.finish(n, True)
            active, terminal = None, (0, 0)
        elif pins["start"]:
            job = JOBS[len(results)]
            expect(n, "start", (None, (0, 0)), (active, terminal))
            expect(n, "command", job.command(), (pins["src"], pins["dst"], pins["length"]))
            active = Ledger(ids, memory, job, n, stats)
        elif active is not None:
            tag = origins[n-1] if origins is not None else None
            if origins is not None:
                expect(n, "target_event", bool(pins["rvalid"] or pins["bvalid"]), tag is not None)
            if active.observe(n, pins | before, tag):
                results[active.job.name] = active.finish(n, False)
                terminal = (int(not active.job.fails), int(active.job.fails))
                active = None
        elif pins["ack"]:
            terminal = (0, 0)
        for key, expected in zip(("busy", "done", "error", "irq"),
                                 (int(active is not None), *terminal, max(terminal))):
            expect(n, key, expected, after[key])
    expect(len(rows), "commands", len(JOBS), len(results))
    expect(len(rows), "ack", (0, 0), terminal)
    return dict(protocol=summary, coverage=dict(stats), jobs=results, image=sha256(memory).hexdigest())

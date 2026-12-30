"""Collect handshakes into transactions; expected state never uses DUT outputs."""
from collections import Counter
from dataclasses import dataclass
from random import Random

from experiments.interconnect.model import MASTER, DEVICE
from experiments.stage78lang import require

BANK_IN = dict(ready=1, version=8, pending=12, errors=8)
BANK_OUT = dict(req=1, wr=1, addr=32, prot=3, wdata=32, wstrb=4, owner=1,
                ack=1, err=1, rdata=32, q_gain=12, q_pending=12, q_errors=8)


def named(prefix, values):
    return {prefix + k: v for k, v in values.items()}


def pair(master, bank):
    return {k: v for i in range(2)
            for k, v in (named(f'm{i}_', master) | named(f's{i}_', bank)).items()}


INPUTS = dict(rst=1) | pair(MASTER, BANK_IN)
OUTPUTS = pair(DEVICE | dict(violation=1), BANK_OUT)


@dataclass(frozen=True)
class Op:
    address: int
    protection: int
    write: int
    data: int
    mask: int


@dataclass(frozen=True)
class Reply:
    write: int
    code: int
    value: int


class Endpoint:
    def __init__(self):
        self.channels = {}
        self.prefer_write = False
        self.active = None

    def sample(self):
        pins = dict.fromkeys(DEVICE, 0)
        for ch in ('aw', 'w', 'ar'):
            pins[ch+'ready'] = int(ch not in self.channels)
        if isinstance(self.active, Reply):
            ch = 'b' if self.active.write else 'r'
            pins[ch+'valid'] = 1
            pins[ch+'resp'] = self.active.code
            if ch == 'r':
                pins['rdata'] = self.active.value
        return pins | {'violation': 0}

    def advance(self, pins, done, bases):
        old = self.sample()
        if isinstance(self.active, Reply):
            if self.active.write and pins['bready']:
                del self.channels['aw'], self.channels['w']
                self.active = None
            elif not self.active.write and pins['rready']:
                del self.channels['ar']
                self.active = None
        elif isinstance(self.active, Op):
            if done:
                self.active = done
        else:
            buffered = self.channels
            can_write = 'aw' in buffered and 'w' in buffered
            if can_write and ('ar' not in buffered or self.prefer_write):
                self.active = Op(*buffered['aw'], 1, *buffered['w'])
            elif 'ar' in buffered:
                self.active = Op(*buffered['ar'], 0, 0, 0)
            if self.active:
                self.prefer_write = not self.active.write
                base = self.active.address & ~31
                if base not in bases:
                    self.active = Reply(self.active.write, 3, 0)
        for ch, fields in [('aw', ('awaddr', 'awprot')), ('ar', ('araddr', 'arprot')),
                           ('w', ('wdata', 'wstrb'))]:
            if pins[ch+'valid'] and old[ch+'ready']:
                self.channels[ch] = tuple(pins[k] for k in fields)


class Window:
    def __init__(self, base, gain):
        self.base, self.gain = base, gain
        self.cells = {gain: 0x123, 8: 0, 12: 0}
        self.order = [0, 1]

    def candidates(self, jobs):
        return [i for i in self.order if isinstance(jobs[i], Op)
                and self.base <= jobs[i].address < self.base + 32]

    def sample(self, jobs, pins):
        out = dict.fromkeys(BANK_OUT, 0)
        out.update(q_gain=self.cells[self.gain], q_pending=self.cells[8], q_errors=self.cells[12])
        owners = self.candidates(jobs)
        if owners:
            i = owners[0]
            op = jobs[i]
            addr = op.address - self.base
            out.update(req=1, owner=i, addr=op.address, prot=op.protection,
                       wr=op.write, wdata=op.data, wstrb=op.mask)
            if pins['ready']:
                readable = self.cells | {4: pins['version']}
                err = addr not in ((self.gain, 8) if op.write else readable)
                out.update(ack=1, err=int(err),
                           rdata=0 if op.write or err else readable[addr])
        return out

    def advance(self, out, pins):
        response = None
        if out['req']:
            i = out['owner']
            self.order = [1-i, i] if out['ack'] else [i, 1-i]
        if out['ack']:
            response = Reply(out['wr'], 2 if out['err'] else 0, out['rdata'])
            offset = out['addr'] - self.base
            if not out['err'] and out['wr']:
                prior = self.cells[offset].to_bytes(2, 'little')
                data = out['wdata'].to_bytes(4, 'little')
                new = bytearray(prior)
                for lane in range(2):
                    if out['wstrb'] >> lane & 1:
                        new[lane] = data[lane] if offset == self.gain else prior[lane] & ~data[lane]
                self.cells[offset] = int.from_bytes(new, 'little') % 4096
            elif not out['err'] and offset == 12:
                self.cells[offset] = 0
        self.cells[8] |= pins['pending']
        self.cells[12] |= pins['errors']
        return response


def pins(row, prefix):
    return {k[len(prefix):]: v for k, v in row.items() if k.startswith(prefix)}


def suite(bases, gain):
    rng = Random(151)
    stats = Counter()
    rows = []
    for tick in range(830):
        reset = int(tick in (0, 137, 433, 639))
        if reset:
            offered = [{}, {}]
        p = dict.fromkeys(INPUTS, 0) | {'rst': reset}
        # All random requests stay asserted until the independent peer accepts.
        # The last 30 cycles drain all three channels, including half writes.
        for i in range(2):
            m = dict.fromkeys(MASTER, 0)
            for ch, tags in [('aw', ('awaddr', 'awprot')), ('w', ('wdata', 'wstrb')),
                             ('ar', ('araddr', 'arprot'))]:
                if tick == 1 and ch == 'ar':
                    offered[i][ch] = (bases[i] + 4, i)
                if 5 <= tick < 800 and ch not in offered[i] and rng.randrange(4) == 0:
                    if ch == 'w':
                        offered[i][ch] = rng.getrandbits(32), rng.randrange(16)
                    else:
                        base = rng.choice((*bases, *bases, *bases, *bases, bases[0] | (1 << 31)))
                        offset = rng.choice([0, gain, gain, 4, 8, 12, 12, 24])
                        offered[i][ch] = base + offset, rng.randrange(8)
                if tick == 800 and ch != 'ar':
                    buffered = clients[i].channels
                    missing = set(('aw', 'w')) - offered[i].keys() - buffered.keys()
                    if ch in missing and len(missing) == 1:
                        offered[i][ch] = (bases[i], 0) if ch == 'aw' else (1, 15)
                if ch in offered[i]:
                    m[ch+'valid'] = 1
                    m.update(zip(tags, offered[i][ch], strict=True))
            for ch in ('r', 'b'):
                m[ch+'ready'] = int(tick < 5 or tick >= 800 or rng.randrange(4) == 0)
            p.update(named(f'm{i}_', m))
            bank = dict(ready=int(tick < 5 or tick >= 800 or rng.randrange(3) != 0),
                        version=0x31+i, pending=1 << rng.randrange(12) if tick % 4 == i else 0,
                        errors=1 << rng.randrange(8) if tick % 3 == i else 0)
            p.update(named(f's{i}_', bank))

        def observe():
            jobs = [client.active for client in clients]
            return {k: v for i in range(2)
                    for k, v in (named(f'm{i}_', clients[i].sample()) |
                                 named(f's{i}_', banks[i].sample(jobs, pins(p, f's{i}_')))).items()}

        before = observe() if tick else None
        if reset:
            clients = [Endpoint(), Endpoint()]
            banks = [Window(base, gain) for base in bases]
            offered = [{}, {}]
        else:
            replies = [None, None]
            for i, bank in enumerate(banks):
                if len(bank.candidates([client.active for client in clients])) == 2:
                    stats['contended'] += 1
                local = pins(before, f's{i}_')
                reply = bank.advance(local, pins(p, f's{i}_'))
                if reply:
                    owner = local['owner']
                    require(replies[owner] is None, tick)
                    replies[owner] = reply
            for i, client in enumerate(clients):
                client.advance(pins(p, f'm{i}_'), replies[i], bases)
                for ch in list(offered[i]):
                    if before[f'm{i}_{ch}ready']:
                        del offered[i][ch]
        rows.append((p, observe(), before))
    require(all(not client.channels and client.active is None for client in clients), 'drain')
    return rows, stats

"""Schedule AXI traffic without consulting the device under test."""
from collections import Counter, deque
from dataclasses import dataclass
from random import Random

from experiments.r6c.protocol import check
from experiments.stage78lang import require

INS = dict(clk=1, rst=1, awvalid=1, awid=1, awaddr=32, awlen=8, awsize=3, awburst=2,
           wvalid=1, wdata=32, wstrb=4, wlast=1, bready=1, arvalid=1, arid=1, araddr=32,
           arlen=8, arsize=3, arburst=2, rready=1, prefer_new=1, enable_read=1, enable_reply=1)
OUTS = dict(awready=1, wready=1, bvalid=1, bid=1, bresp=2, arready=1, rvalid=1, rid=1,
            rdata=32, rresp=2, rlast=1, rd=1, rd_word=3, wr=1, wr_word=3, wr_data=32,
            wr_strb=4, writes=16, violation=1)
IDLE = {name: 0 for name in INS if name != 'clk'}
START = 0xff0
IMAGE = (0x11223344, 0x55667788, 0x99aabbcc, 0xddeeff00,
         0x01234567, 0x89abcdef, 0xcafebabe, 0xfefefefe)


def request(name, ident, addr, beats, size=2, burst=1):
    return {name + k: v for k, v in
            dict(valid=1, id=ident, addr=addr, len=beats-1, size=size, burst=burst).items()}


@dataclass(eq=False)
class Command:
    ident: int
    beats: deque
    fault: bool

    @classmethod
    def receive(cls, ch, pins):
        start = pins[ch + 'addr']
        beats = deque(start + 4*i for i in range(pins[ch + 'len'] + 1))
        bad = (len(beats) > 4 or start % 4 != 0 or pins[ch+'size'] != 2 or pins[ch+'burst'] != 1
               or start < START or beats[-1] >= START + 32 or start // 4096 != beats[-1] // 4096)
        return cls(pins[ch+'id'], beats, bad)


def select(items, reverse, write=False):
    candidates = [cmd for cmd in items if not write or not cmd.beats]
    if not candidates:
        return None
    # Only the oldest command of each ID can be a contender.
    heads = {}
    for item in candidates:
        heads.setdefault(item.ident, item)
    return list(heads.values())[-1 if reverse else 0]


class Device:
    def __init__(self):
        self.storage = bytearray().join(v.to_bytes(4, 'little') for v in IMAGE)
        self.counts = Counter()
        self.rows = []
        self.clear()

    def clear(self):
        self.rd, self.wr = [], []
        self.sealed_r = self.sealed_w = False
        self.b = self.r = None
        self.posts = 0

    def observe(self, pins):
        reverse = pins['prefer_new']
        p = dict.fromkeys(OUTS, 0)
        p['awready'] = int(len(self.wr) < 2 and not self.sealed_w)
        p['arready'] = int(len(self.rd) < 2 and not self.sealed_r)
        p['writes'] = self.posts
        if self.b:
            p.update(bvalid=1, bid=self.b.ident, bresp=2*int(self.b.fault))
        if self.r:
            cmd, data = self.r
            p.update(rvalid=1, rid=cmd.ident, rdata=data, rlast=int(not cmd.beats),
                     rresp=2*int(cmd.fault))
        elif pins['enable_read'] and self.rd:
            rd = select(self.rd, reverse)
            if not rd.fault:
                p.update(rd=1, rd_word=(rd.beats[0]-START)//4)
        wr = next((cmd for cmd in self.wr if cmd.beats), None)
        if wr:
            p['wready'] = 1
            if (pins['wvalid'] and pins['wstrb'] and not wr.fault and
                    pins['wlast'] == int(len(wr.beats) == 1)):
                p.update(wr=1, wr_word=(wr.beats[0]-START)//4,
                         wr_data=pins['wdata'], wr_strb=pins['wstrb'])
        return p

    def commit(self, pins, p):
        if pins['rst']:
            self.clear()
            return
        if self.r:
            if pins['rready']:
                if p['rlast']:
                    self.rd.remove(self.r[0])
                    self.sealed_r = bool(self.rd)
                self.r = None
        elif pins['enable_read'] and self.rd:
            cmd = select(self.rd, pins['prefer_new'])
            offset = cmd.beats.popleft() - START
            self.r = cmd, 0 if cmd.fault else int.from_bytes(self.storage[offset:offset+4], 'little')
            self.sealed_r = True
        if self.b:
            if pins['bready']:
                self.wr.remove(self.b)
                self.sealed_w = bool(self.wr)
                self.b = None
        elif pins['enable_reply']:
            self.b = select(self.wr, pins['prefer_new'], write=True)
        if p['rd'] and p['wr'] and p['rd_word'] == p['wr_word']:
            self.counts['same_word'] += 1
        if p['wr']:
            self.counts['writes'] += 1
            self.posts += 1
            for i, byte in enumerate(p['wr_data'].to_bytes(4, 'little')):
                if (p['wr_strb'] >> i) & 1:
                    self.storage[p['wr_word']*4+i] = byte
                    self.counts['bytes'] += 1
        if p['wready'] and pins['wvalid']:
            cmd = next(item for item in self.wr if item.beats)
            cmd.beats.popleft()
            cmd.fault |= pins['wlast'] != int(not cmd.beats)
            if not cmd.beats:
                self.sealed_w = True
        for channel, queue in [('ar', self.rd), ('aw', self.wr)]:
            if p[channel+'ready'] and pins[channel+'valid']:
                cmd = Command.receive(channel, pins)
                if any(c.ident == cmd.ident for c in queue):
                    self.counts[channel + '_same_id'] += 1
                queue.append(cmd)

    def tick(self, **active):
        pins = IDLE | active
        before = self.observe(pins)
        self.commit(pins, before)
        row = dict(inputs=pins, expect=self.observe(pins))
        if self.rows:
            row['before'] = before
        self.rows.append(row)
        return before

    def drain(self):
        for _ in range(32):
            if not self.wr and not self.rd:
                return
            self.tick(enable_reply=1, enable_read=1, rready=1, bready=1, prefer_new=1)
        raise AssertionError("unfinished transfer")


def pair(dev, same):
    dev.tick(**request('aw', 0, 0xff8, 2), **request('ar', 0, 0xff8, 2))
    dev.tick(**request('aw', 0 if same else 1, 0x1010 if same else 0x1004, 1),
             **request('ar', 0 if same else 1, 0x1004, 1))
    dev.tick(wvalid=1, wdata=0x13572468, wstrb=15, enable_read=int(same))
    dev.tick(wvalid=1, wdata=0x800000aa, wstrb=3, wlast=1)
    dev.tick(wvalid=1, wdata=0x4a9876bb, wstrb=15, wlast=1)
    dev.tick(enable_reply=1, enable_read=1, prefer_new=1)
    dev.tick(enable_reply=1, enable_read=1, prefer_new=0)
    dev.drain()


def traffic():
    dev = Device()
    dev.tick(rst=1)
    pair(dev, False)
    pair(dev, True)
    # W is offered before any AW. Backpressure must prevent duplicate effects.
    lead = dict(wvalid=1, wdata=0xabcdef08, wstrb=15, wlast=1)
    require(not dev.tick(**lead)['wready'], 'accepted W without address')
    require(not dev.tick(**lead, **request('aw', 0, 0xff4, 1))['wready'], 'early W')
    require(dev.tick(**lead)['wready'], 'unaccepted W')
    dev.drain()
    # One write survives the reset that cancels the remainder and two replies.
    dev.tick(**request('aw', 0, 0xff0, 2), **request('ar', 0, 0xff4, 1))
    dev.tick(wvalid=1, wdata=0xaa443322, wstrb=15, enable_read=1)
    dev.tick(rst=1, wvalid=1, wlast=1, wstrb=15)
    # A legal INCR burst can miss the window but must still be drained.
    dev.tick(**request('aw', 1, 0x100c, 2), **request('ar', 1, 0x100c, 2))
    dev.tick(wvalid=1, wdata=0xc001feed, wstrb=15)
    dev.tick(wvalid=1, wdata=0xfa57, wstrb=3, wlast=1)
    dev.drain()
    rng = Random(151)
    queues = {key: deque() for key in ('aw', 'w', 'ar')}
    for _ in range(45):
        for ch in ('aw', 'ar'):
            n = rng.randrange(1, 5)
            addr = START + 16*rng.randrange(2) + 4*rng.randrange(5-n)
            queues[ch].append(request(ch, rng.randrange(2), addr, n))
            if ch == 'aw':
                for i in range(n):
                    mask = rng.choice([1, 3, 7, 15]) if i+1 == n else 15
                    queues['w'].append(dict(wvalid=1, wlast=int(i+1 == n), wstrb=mask,
                                            wdata=rng.getrandbits(32)))
    active = set()
    for _ in range(1200):
        pins = {k: rng.randrange(2) for k in
                ['enable_read', 'enable_reply', 'prefer_new', 'bready', 'rready']}
        for ch, waiting in queues.items():
            if waiting and (ch in active or rng.randrange(3)):
                active.add(ch)
                pins.update(waiting[0])
        p = dev.tick(**pins)
        for ch in active.copy():
            if p[ch+'ready']:
                queues[ch].popleft()
                active.remove(ch)
        if not any(queues.values()):
            break
    require(not any(queues.values()), 'traffic did not drain')
    dev.drain()
    # Read back all bytes, not merely the last commanded location.
    for page in [START, START+16]:
        dev.tick(**request('ar', 1, page, 4))
        dev.drain()
    checked = check([(r['inputs'], r['expect'], r.get('before')) for r in dev.rows],
                    ids=2, depth=2)
    require(checked['peak'] == dict(write=2, read=2)
            and all(checked['bypass_beats'].values()) and all(checked['stalls'].values())
            and all(checked['cancelled'].values()), checked)
    valid = len(dev.rows)
    counts = dict(dev.counts)
    require(min(counts[k] for k in ('ar_same_id','aw_same_id','same_word')) > 0, counts)
    # Negative inputs deliberately outside the legal five-channel contract.
    for addr, n, size, kind in [(0xffc, 2, 2, 1), (0xff1, 1, 2, 1),
                                (0xff0, 1, 1, 1), (0xff0, 1, 2, 0), (0xff0, 5, 2, 1)]:
        dev.tick(**request('aw', 0, addr, n, size, kind), **request('ar', 1, addr, n, size, kind))
        for beat in range(n):
            dev.tick(wvalid=1, wlast=int(beat+1 == n), wdata=0xdeadbeef, wstrb=15)
        dev.drain()
    dev.tick(**request('aw', 1, 0x1000, 2))
    dev.tick(wvalid=1, wlast=1, wstrb=15)
    dev.tick(wvalid=1, wlast=1, wstrb=15)
    dev.drain()
    require(counts['writes'] == dev.counts['writes'], 'malformed inputs changed memory')
    return dev.rows, dict(legal=valid, errors=len(dev.rows)-valid, effects=counts, bus=checked)

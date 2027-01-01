"""Schedule whole transfers in absolute ticks, independently of the synchronizer RTL."""
from bisect import bisect_right

from experiments.stage78lang import require


INPUTS = dict(rst_src=1, rst_dst=1, offer=1, ticket=5, upper=1, tail=1, lo=4, hi=4, take=1, side=4)
OUTPUTS = dict(ready=1, valid=1, tag_out=5, upper_out=1, tail_out=1, byte_out=8,
               stored=16, committed=1, echo=4)
# Ticket, upper byte select, final segment, data byte.
WRITES = [(17, 0, 0, 0xa5), (17, 1, 1, 0x3c), (2, 1, 0, 0xf0), (2, 0, 1, 0x18),
          (31, 0, 0, 0x09), (31, 1, 1, 0xff), (16, 1, 0, 0x02), (16, 0, 1, 0x81)]
WORDS = [0x3ca5, 0xf018, 0xff09, 0x0281]
IDLE = (0, 0, 0, 0)


def calendar(tx, rx, release, cut):
    """A simultaneous peer edge observes the old phase, never the new one."""
    sent, visible, delivered, ready = [], [], [], []
    for _ in WRITES:
        post = ready[-1] + tx if ready else 0
        sent.append(post)
        # Two subsequent receive edges for the request and another for the RAM.
        visible.append((post // rx + 3) * rx)
        # A full reverse cut cannot refill until one edge after the previous pop.
        space = (delivered[-1] + rx if delivered else 0) if cut else release
        retired = max(visible[-1] + rx, space)
        delivered.append(max(retired, release))
        ready.append((retired // tx + 2) * tx)
    return sent, visible, delivered, ready


def vectors(width, tx=1, rx=1, blocked=20, cut=True):
    release = blocked * rx
    sent, visible, delivered, ready = calendar(tx, rx, release, cut)
    memory = bytearray(2)
    snapshots = [0]
    for _, upper, _, value in WRITES:
        memory[upper] = value
        snapshots.append(int.from_bytes(memory, 'little'))

    def side(t):
        return (3*t + 5) % 16

    def pins(t):
        posts = bisect_right(sent, t)
        n = bisect_right(delivered, t)
        valid = n < len(WRITES) and visible[n] <= t
        tag, upper, tail, value = WRITES[n] if valid else IDLE
        pulse = n > 0 and delivered[n-1] + rx > t and WRITES[n-1][2]
        return dict(ready=int(not posts or ready[posts-1] <= t), valid=int(valid),
                    tag_out=tag % (1 << width), upper_out=upper, tail_out=tail, byte_out=value,
                    stored=snapshots[n], committed=int(pulse), echo=side(t - t % tx) if t >= 0 else 0)

    reset = dict.fromkeys(INPUTS, 0) | dict(rst_src=1, rst_dst=1)
    rows = [dict(inputs=reset | dict(clk_src=0, clk_dst=0)),
            dict(inputs=reset | dict(clk_src=1, clk_dst=1), expect=pins(-1))]
    for t in range(ready[-1] + 2*max(tx, rx) + 1):
        clk_src, clk_dst = int(t % tx == 0), int(t % rx == 0)
        if not (clk_src or clk_dst):
            continue
        i = bisect_right(sent, t-1)
        ticket, upper, tail, byte = WRITES[i] if i < len(WRITES) else IDLE
        data = dict(rst_src=0, rst_dst=0, offer=int(i < len(WRITES)), ticket=ticket,
                    upper=upper, tail=tail, lo=byte % 16, hi=byte // 16,
                    take=int(t >= release), side=side(t))
        rows.append(dict(inputs=data | dict(clk_src=0, clk_dst=0), expect=pins(t-1)))
        rows.append(dict(inputs=data | dict(clk_src=clk_src, clk_dst=clk_dst), expect=pins(t)))
    return rows


def suite(width):
    blocked = vectors(width)
    # Reset together with two pending writes, then resend from a clean epoch.
    cases = dict(free=vectors(width, blocked=0), cancelled=blocked[:42],
                 blocked=blocked, fast_src=vectors(width, 2, 3), slow_src=vectors(width, 3, 2))
    rows = []
    offsets = {}
    for name, group in cases.items():
        if rows:
            group[0] = group[0] | dict(expect=rows[-1]['expect'])
        offsets[name] = slice(len(rows), len(rows) + len(group))
        rows.extend(group)
    return rows, offsets


def audit(rows, outputs, width, name):
    """Count real handshakes on rising edges and inspect committed output, not input intent."""
    sent, delivered, words, payloads = [], [], [], []
    tx = rx = held = 0
    for index in range(3, len(rows), 2):
        pins = rows[index]['inputs']
        before, after = outputs[index-1:index+1]
        if pins['clk_src'] and pins['offer'] and before['ready']:
            sent.append(tx)
            held += int(not pins['take'])
        if pins['clk_dst']:
            if pins['take'] and before['valid']:
                delivered.append(rx)
                payloads.append(tuple(before[k] for k in ('tag_out', 'upper_out', 'tail_out', 'byte_out')))
            if after['committed']:
                words.append(after['stored'])
        tx += pins['clk_src']
        rx += pins['clk_dst']
    if name == 'cancelled':
        require(sent == [0, 7] and not delivered and not words, (sent, delivered, words))
    else:
        expected = [(ticket % (1 << width), *rest) for ticket, *rest in WRITES]
        require(len(sent) == len(WRITES) and payloads == expected and words == WORDS,
                (sent, payloads, words))
    result = dict(sent_src_edges=sent, delivered_dst_edges=delivered, committed_words=words, held=held)
    if name == 'free':
        require(sent[0] == 0 and delivered == list(range(4, 54, 7)), result)
        result.update(latency=delivered[0]-sent[0], interval=delivered[1]-delivered[0])
    elif name == 'blocked':
        require(held == 2 and sent[:2] == [0, 7] and delivered[:2] == [20, 21], result)
    elif name == 'bypass':
        require(held == 1 and sent[:2] == [0, 23], result)
    return result

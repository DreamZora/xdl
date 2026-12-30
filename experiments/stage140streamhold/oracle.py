"""Freeze independent traffic and byte-order checks before inspecting the new library."""
from collections import Counter, deque
from itertools import chain
from random import Random
from types import SimpleNamespace

from experiments.stage8c import Design
from experiments.stage8c.oracle import Crossing


def journal(n, d, *, upgrade=False, public=False):
    w = 10 if upgrade else 8
    pins = dict(tx=1, rx=1, rst=1, submit=1, octet=8, take=1)
    outputs = dict(room=1, sealed=1, stored=1, source_word=w*n,
                   posted=1, target_word=w*n, valid=1, data_out=8)
    if upgrade:
        pins.update(severity=2)
        outputs.update(level_out=2)
    design = SimpleNamespace(top='journal', name='journal', inputs=pins, outputs=outputs)
    events, counts = [], Counter()
    source, dest, outstanding = deque(), deque(), deque()
    bridge = Crossing(Design('AsyncFifo', w*n, d))
    rng = Random(3107 if public else 27943)
    serial = 0
    batches = []
    offer = None

    def pack(group):
        return sum(sample << (w*i) for i, sample in enumerate(group))

    def sample(inputs):
        q = bridge.outputs()
        full = len(source) == n
        room = bridge.src_edges >= 3 and (not full or q['ready_in'])
        item = dest[0] if dest else 0
        values = dict(room=int(room), sealed=int(full), stored=q['ready_in'],
                      source_word=pack(source) if full else 0, posted=q['valid_out'],
                      target_word=pack(batches[q['data_out']]) if q['valid_out'] else 0,
                      valid=int(bool(dest)), data_out=item & 255)
        if upgrade:
            values.update(level_out=item >> 8)
        events.append((inputs, values))
        return values

    def reset():
        nonlocal offer
        counts['cancelled'] += len(outstanding)
        counts['partial_tx'] += int(0 < len(source) < n)
        counts['partial_rx'] += int(0 < len(dest) < n)
        outstanding.clear()
        source.clear()
        dest.clear()
        offer = None
        idle = dict.fromkeys(pins, 0)
        bridge.step(rst_n=0)
        sample(idle | {'rst': 1})
        bridge.step(rst_n=1)
        sample(idle)
        counts['restarts'] += 1

    def tick(tx, rx, issue=True, take=False):
        nonlocal offer, serial
        if offer is None and issue:
            # Deliberately duplicate adjacent data with different severities.
            data = (serial // 2 * 97) % 256
            offer = data | ((serial % 4) << 8 if upgrade else 0)
            serial += 1
        inputs = dict(tx=0, rx=0, rst=0, submit=int(offer is not None),
                      octet=offer & 255 if offer is not None else 173, take=int(take))
        if upgrade:
            inputs.update(severity=offer >> 8 if offer is not None else 3)
        seen = sample(inputs)
        bundle = tuple(source) if seen['sealed'] else ()
        read = bridge.dst_edges >= 3 and (not dest or (len(dest) == 1 and take))
        counts['both'] += int(tx and rx)
        if rx:
            if take and dest:
                assert outstanding.popleft() == dest.popleft()
                counts['delivered'] += 1
                counts['replaced_rx'] += int(read and seen['posted'])
            elif dest:
                counts['stalled_rx'] += 1
            if seen['posted'] and read:
                assert not dest
                dest.extend(batches[bridge.queued[0]])
        if tx:
            send = seen['sealed'] and seen['stored']
            if send:
                source.clear()
            if offer is not None and seen['room']:
                outstanding.append(offer)
                source.append(offer)
                counts['accepted'] += 1
                counts['replaced_tx'] += int(send)
                offer = None
            elif offer is not None and bridge.src_edges >= 3:
                counts['stalled_tx'] += 1

        if bundle and tx and seen["stored"]:
            batches.append(bundle)
        # The common ordinal oracle samples the destination on a falling edge.
        bridge.step(clk_src=int(tx), clk_dst=int(not rx), valid_in=seen['sealed'],
                    data_in=len(batches)-1, ready_out=int(read))
        sample(inputs | dict(tx=int(tx), rx=int(rx)))
        bridge.step(clk_src=0, clk_dst=1)
        sample(inputs)
        assert list(chain(dest, *(batches[i] for i in bridge.queued), source)) == list(outstanding)
        assert counts['accepted'] == counts['delivered'] + counts['cancelled'] + len(outstanding)
        counts['full'] += int(len(outstanding) == (d+2)*n)

    reset()
    for _ in range(3 + n - 1):
        tick(True, False)
    reset()
    for _ in range((d+2)*n + 25):
        tick(True, True)
    for _ in range(n-1):
        tick(False, True, False, True)
    reset()
    for i in range(43 if public else 680):
        tx = i % 3 != 1 and not 176 <= i <= 215
        rx = i % 4 != 1 and not 361 <= i <= 415
        tick(tx, rx, rng.randrange(6) != 4, rng.randrange(5) < 3)
        if i in (85, 207, 407):
            reset()
    # Complete any partial group and then drain without introducing a new one.
    for i in range(300):
        tick(True, True, 0 < len(source) < n, True)
        if offer is None and not outstanding:
            break
    assert not outstanding and offer is None
    for key in ('stalled_tx', 'stalled_rx', 'both', 'replaced_tx', 'replaced_rx', 'full'):
        assert counts[key], (n, d, key)
    if n > 1:
        assert counts['partial_tx'] and counts['partial_rx']
    return design, events, dict(counts)

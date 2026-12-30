"""Test stimulus for two single-credit lanes. Counts are unbounded, not toggle bits."""
from types import SimpleNamespace
import json
from pathlib import Path
import sys

from experiments.stage8c.bench import prepare

DUT = SimpleNamespace(top="two_lane",
                      inputs=dict(emit_clk=1, read_clk=1, emit_rst=1, read_rst=1,
                                  offer_a=1, offer_b=1, take_a=1, take_b=1),
                      outputs=dict(space_a=1, space_b=1, valid_a=1, valid_b=1, pairs=4))


def drives():
    # Leave inputs stable throughout each rising edge, including simultaneous edges.
    for tick in range(540):
        reset = tick == 0
        active = tick < 390 or 410 <= tick < 520
        tx = tick % 5 != 1 and tick not in range(210, 245)
        rx = tick % 3 != 2 and tick not in range(80, 106)
        if tick >= 390:
            tx = rx = True
        inputs = dict(emit_rst=int(reset), read_rst=int(reset),
                      offer_a=int(active and tick % 7 != 0), offer_b=int(active and tick % 11 < 7),
                      take_a=int(not active or tick % 13 >= 3), take_b=int(not active or tick % 5 < 3))
        if 410 <= tick < 520:
            inputs.update(offer_a=1, offer_b=1, take_a=1, take_b=1)
        yield dict(emit_clk=0, read_clk=0, **inputs)
        yield dict(emit_clk=int(tx), read_clk=int(rx), **inputs)


def events():
    # A transfer's remote visibility is delayed by two strictly later local samples.
    sent, delivered = [0, 0], [0, 0]
    seen, credits = [0, 0], [0, 0]
    rx_pending, tx_pending = [], []
    emitted = reads = pairs = 0
    trace = []
    simultaneous = 0
    for i, inp in enumerate(drives()):
        tx, rx = inp['emit_clk'], inp['read_clk']
        emitted += tx
        reads += rx
        simultaneous += tx and rx
        moved = 0
        for j, lane in enumerate('ab'):
            if tx and inp['offer_' + lane] and not inp['emit_rst'] and credits[j] == sent[j]:
                sent[j] += 1
                rx_pending.append((reads + 2, j))
            if rx and inp['take_' + lane] and seen[j] > delivered[j]:
                delivered[j] += 1
                moved += 1
                tx_pending.append((emitted + 2, j))
        pairs += int(moved == 2)
        for agenda, current, target in [(rx_pending, reads, seen), (tx_pending, emitted, credits)]:
            while agenda and agenda[0][0] == current:
                _, lane = agenda.pop(0)
                target[lane] += 1
        for lane in range(2):
            if not (credits[lane] <= delivered[lane] <= seen[lane] <= sent[lane] <= credits[lane]+1):
                raise ValueError("crossing allowed more than one item in flight")
        out = dict(space_a=int(sent[0] == credits[0]), space_b=int(sent[1] == credits[1]),
                   valid_a=int(seen[0] != delivered[0]), valid_b=int(seen[1] != delivered[1]),
                   pairs=pairs % 16)
        if not i:
            out = {key: None for key in DUT.outputs}
        trace.append((inp, out))
    if not (sent == delivered == credits and pairs > 16 and min(sent) > pairs):
        raise ValueError((sent, delivered, credits, pairs))
    print(f"{len(trace)} events; simultaneous edges={simultaneous}; "
          f"accepted=delivered={sent}; pairs={pairs}")
    return trace


if __name__ == "__main__":
    work = Path(sys.argv[1])
    rows = events()
    prepare(work, DUT, rows)
    (work / 'events.jsonl').write_text(''.join(
        json.dumps(dict(inputs=inp, expect=out)) + '\n' for inp, out in rows
    ))

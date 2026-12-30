"""Check hidden and accepted uninitialized bits through an A=2 to B=3 converter."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from experiments.stage92.delay import Case
from experiments.stage141ram.__main__ import direct
from experiments.stage141hold.__main__ import encode, run
from experiments.stage143memory.__main__ import events, values
from experiments.stage143memory.hardware import hardware

HERE = Path(__file__).resolve().parent
INPUTS = dict(clk=1, rst=1, addr=1, data=8, mask=8, valid=1, keep=2, last=1, ready=1)
OUTPUTS = dict(raw=8, room=1, present=1, items=12, used=3, tail=1)


def reference():
    # Expected visible groups are written directly, newest nibble first.
    # The low nibble of address 1 is never initialized.
    cold = 'x' * 8
    a, b = '1001x1x1', '1100xxxx'
    filled = '10011111'
    blank = ('000000000000', '000', 0, 0)
    full = ('1001x1x11100', '111', 1, 1)
    short = ('000000001100', '001', 1, 1)
    empty = ('000000000000', '000', 1, 1)
    head = ('xxxx10011111', '111', 0, 1)
    hole = ('00000000xxxx', '001', 1, 1)
    group = None

    def edge(raw, updated, result, room, room_after, addr=0, data=0, mask=0,
             rst=0, valid=1, keep=3, last=1, ready=0):
        nonlocal group
        pins = dict(rst=rst, addr=addr, data=data, mask=mask, valid=valid,
                    keep=keep, last=last, ready=ready)

        def view(word, frame, capacity):
            if frame is None:
                return {name: 'x' * width for name, width in OUTPUTS.items()}
            items, used, tail, present = frame
            return dict(raw=word, items=items, used=used, tail=str(tail),
                        present=str(present), room=str(capacity))

        yield dict(pins, clk=0), view(raw, group, room)
        group = result
        yield dict(pins, clk=1), view(updated, group, room_after)

    yield from edge(cold, cold, blank, None, 1, rst=1)
    yield from edge(cold, a, blank, 1, 1, data=0x95, mask=0xf5, valid=0)
    yield from edge(cold, b, blank, 1, 1, addr=1, data=0xc0, mask=0xf0, valid=0)
    # Select only known C, then take both lanes of address 0.
    yield from edge(b, b, blank, 1, 1, addr=1, keep=2, last=0)
    yield from edge(a, a, full, 1, 0)
    # Updating the source cannot change an already stalled frame.
    yield from edge(a, filled, full, 0, 0, data=10, mask=10, valid=0)
    yield from edge(b, b, full, 0, 0, addr=1, keep=2)
    yield from edge(b, b, short, 1, 1, addr=1, keep=2, ready=1)
    yield from edge(b, b, empty, 1, 1, addr=1, keep=0, ready=1)
    yield from edge(filled, filled, empty, 0, 0, last=0)
    yield from edge(filled, filled, blank, 1, 1, last=0, ready=1)
    # Now the same uninitialized low nibble is valid. C spills to the next group.
    yield from edge(b, b, head, 1, 0, addr=1)
    yield from edge(b, b, short, 0, 1, addr=1, valid=0, ready=1)
    yield from edge(b, b, hole, 1, 1, addr=1, keep=1, ready=1)
    yield from edge(b, b, blank, 0, 1, addr=1, rst=1)
    yield from edge(b, b, empty, 1, 0, addr=1, keep=0)
    yield from edge(b, b, blank, 1, 1, addr=1, valid=0, ready=1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--library-root', type=Path, default=HERE.parent / 'lib')
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    library = args.library_root.resolve(strict=True)
    source = (HERE / 'ram_lanes.xdl').read_text()
    if (library / 'std/stream.xdl').is_file():
        source = source.replace('import trial.flows', 'import std.stream as flows')
    rows = list(reference())
    records = [dict(inputs=pins, expect=values(bits)) for pins, bits in rows]
    require((HERE / 'stall.jsonl').read_text() == encode(records[:12]), 'stale example')
    with TemporaryDirectory() as temp:
        work = Path(temp)
        module = work / 'ram_lanes.xdl'
        cmd = [module.name, '--library-root', library]
        for engine in ('interpreter', 'orc'):
            module.write_text(source.replace('src.keep = selected', 'src.keep = 3'))
            prefix = run(work, [exe, *cmd, '--engine', engine, '--events', '-', '--known-bits'],
                         encode(records), 1, 'E_MISMATCH: event 10 signal=tail expected=1 actual=0')
            require(len(prefix) == 9, 'bad prefix on incorrect frame termination')
            module.write_text(source)
            events(direct(work, exe), engine, cmd, rows)
            print(engine, len(rows), 'events matched')
        case = Case(module.stem, module.stem, source, INPUTS, OUTPUTS, {}, rows, {})
        costs = hardware(work, [exe, *cmd], case)
        require(set(costs) == {'v', 'sv', 'rtlil', 'gates'}, costs)
        print('raw + synthesized', costs)


if __name__ == '__main__':
    main()

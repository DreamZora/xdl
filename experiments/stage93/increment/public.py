"""Independent, fully observed edits on the IRQ tree and three N3 convolutions."""
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from ...conv.project import stage_sources
from ...irq_scale.generate import SOURCE, bank, tree
from ...irq_scale.model import MASK, suite
from ...stage5.runner import edit


def irq_rows(offset, *, clear_wins=False, swap=False, extra=False):
    """Flat scoreboard. A lane keeps arrivals unless the new claim rule clears it."""
    pending = enabled = 0
    rows = []
    for pins, _, _ in suite(quick=True)[0]:
        shift = pins['bank'] * 32

        def observe():
            eligible = pending & enabled
            selected = (eligible & -eligible).bit_length() - 1
            valid = int(bool(eligible))
            values = dict(pending=pending >> shift & MASK, enabled=enabled >> shift & MASK,
                          irq=valid, winner=(selected + offset) % 1024 if valid else 0,
                          accepted=valid & pins['claim'])
            if extra:
                values['lane_id'] = max(0, selected) % 32
            return values

        before = observe()
        if pins['rst']:
            pending = enabled = 0
        else:
            events = [pins[f'events{i}'] for i in range(32)]
            if swap:
                events[0], events[-1] = events[-1], events[0]
            pulse = sum(value << (i * 32) for i, value in enumerate(events))
            active = pending & enabled
            clear = active & -active if pins['claim'] else 0
            pending = ((pending | pulse) & ~clear if clear_wins else (pending & ~clear) | pulse)
            if pins['configure']:
                enabled = (enabled & ~(MASK << shift)) | pins['mask'] << shift
        row = dict(inputs=pins, expect=observe())
        if rows:
            row['before'] = before
        rows.append(row)
    return rows


def exchange(source, left, right):
    swapped = edit(source, left, '@swap@')
    swapped = edit(swapped, right, left)
    return edit(swapped, '@swap@', right)


def irq():
    top, provider, leaf = 'IrqTree.xum', 'IrqBank.xum', 'IrqCell.xum'
    source = edit(tree(32), 'module IrqTree(', 'module IrqTree[OFFSET: pos = 1](')
    source = edit(source, '= cat(chosen, lane)', '= any_irq ? cat(chosen, lane) +% OFFSET : 0')
    cell = (SOURCE / leaf).read_text()
    files = {top: source, provider: bank(), leaf: cell}
    base = dict(name='baseline', top=top, dependency=provider, files=files,
                children=1056, params=dict(OFFSET=1), rows=irq_rows(1))
    yield base
    changed = edit(cell, 'pulse | (latched & !take)', '(pulse | latched) & !take')
    files = files | {leaf: changed}
    current = dict(base, name='leaf', files=files, rows=irq_rows(1, clear_wins=True))
    yield current
    broken = edit(changed, 'pending = latched', 'pending = missing')
    yield dict(current, name='bad_leaf', files=files | {leaf: broken}, error='E_NAME', primary=leaf)
    yield dict(current, name='fix_leaf')
    current = dict(current, name='param', params=dict(OFFSET=17), rows=irq_rows(17, clear_wins=True))
    yield current
    swapped = exchange(source, 'events = events0,', 'events = events31,')
    files = files | {top: swapped}
    yield dict(current, name='bad_route', files=files, error='E_MISMATCH',
               event=dict(index=2, phase='after', signal='pending', expected=1 << 31, actual=1))
    yield dict(current, name='fix_route')
    yield dict(current, name='reroute', files=files, rows=irq_rows(17, clear_wins=True, swap=True))
    entry = edit(swapped.replace('.winner', '.offset_in_group'), 'out accepted: bit',
                 'out accepted: bit, out lane_id: uint[5]')
    entry = edit(entry, 'drive accepted = grant', 'drive accepted = grant\n        drive lane_id = lane')
    files = files | {provider: bank().replace('winner', 'offset_in_group'), top: entry}
    yield dict(current, name='port', files=files,
               rows=irq_rows(17, clear_wins=True, swap=True, extra=True))
    yield dict(base, name='restore')


def channels():
    pins = ['in clk: clock', 'in rst: bit', 'in weights: uint[32]']
    instances, drives = [], []
    for i in range(3):
        pins.extend([f'in pixels{i}: uint[32]', f'in ready{i}: bit', f'out valid{i}: bit',
                     f'out addr{i}: uint[8]', f'out raw{i}: uint[32]', f'out value{i}: uint[8]',
                     f'out high{i}: bit'])
        instances.extend([f'inst c{i} = Conv(clk = clk, rst = rst, valid_in = 1, a_in = pixels{i},',
                          f'               b_in = weights, ready_out = ready{i})'])
        drives.extend([f'drive valid{i} = c{i}.valid_out', f'drive addr{i} = c{i}.out_addr',
                       f'drive raw{i} = c{i}.out_sum', f'drive value{i} = c{i}.out_value',
                       f'drive high{i} = c{i}.out_sum > THRESHOLD'])
    return ('module channels[THRESHOLD: pos = 150](\n    ' + ',\n    '.join(pins) +
            '\n) {\n    sync rising(clk) reset high(rst) {\n        ' +
            '\n        '.join(instances + drives) + '\n    }\n}\n')


def image_rows(threshold, *, bias=128, swap=False, extra=False):
    # With continuous offers the seventh block retires after four loads and
    # seven launch-to-next-launch intervals, each seventeen rising edges.
    first = 4 + 7 * 17
    positions = [0, 0, 0]
    rows = []
    for edge in range(151):
        pins = dict(rst=int(not edge), weights=0x08070605)
        for i in range(3):
            pins[f'pixels{i}'] = 0x04030201 + i * 0x01010101
            pins[f'ready{i}'] = int((edge + 2 * i) % 5 != 0)

        def observe(t):
            result = {}
            for i, count in enumerate(positions):
                valid = int(t >= first and count < 16)
                row, col = divmod(count, 4)
                channel = 2 - i if swap else i
                value = valid * 27 * (row + 1 + channel) * (col + 5)
                scaled = Fraction((value + (bias, -128, 127, -127)[col]) * 3, 256)
                result[f'valid{i}'] = valid
                result[f'addr{i}'] = valid * (row * 5 + col)
                result[f'raw{i}'] = value
                result[f'value{i}'] = valid * (round(scaled) & 255)
                result[f'high{i}'] = int(value > threshold)
            if extra:
                result['occupied'] = int(any(result[f'valid{i}'] for i in range(3)))
            return result

        before = observe(edge - 1)
        for i in range(3):
            positions[i] += pins[f'ready{i}'] * before[f'valid{i}']
        row = dict(inputs=pins, expect=observe(edge))
        if edge:
            row['before'] = before
        rows.append(row)
    if positions != [16, 16, 16]:
        raise ValueError(f'incomplete first tile {positions}')
    return rows


def conv():
    top, provider, leaf = 'channels.xum', 'Conv.xum', 'Quant.xum'
    with TemporaryDirectory() as tmp:
        # Historical convolution sources retain their original names in Git.
        files = {p.with_suffix('.xum').name: p.read_text() for p in stage_sources(Path(tmp))}
    source = files[top] = channels()
    base = dict(name='baseline', files=files, top=top, dependency=provider,
                params=dict(THRESHOLD=150), rows=image_rows(150), children=135)
    yield base
    bias = edit(files[leaf], 'lane == 0 ? 128', 'lane == 0 ? 384')
    files = files | {leaf: bias}
    current = dict(base, name='leaf', files=files, rows=image_rows(150, bias=384))
    yield current
    broken = edit(bias, 'wide +% bias', 'wide +% missing')
    yield dict(current, name='bad_leaf', files=files | {leaf: broken}, error='E_NAME', primary=leaf)
    yield dict(current, name='fix_leaf')
    current = dict(current, name='param', params=dict(THRESHOLD=300), rows=image_rows(300, bias=384))
    yield current
    swap = exchange(source, 'a_in = pixels0', 'a_in = pixels2')
    files = files | {top: swap}
    yield dict(current, name='bad_route', files=files, error='E_MISMATCH',
               event=dict(index=124, phase='after', signal='raw0', expected=135, actual=405))
    yield dict(current, name='fix_route')
    yield dict(current, name='reroute', files=files, rows=image_rows(300, bias=384, swap=True))
    entry = edit(swap.replace('.out_value', '.quantized'), 'out high2: bit',
                 'out high2: bit, out occupied: bit')
    entry = edit(entry, '    }\n}', '        drive occupied = c0.valid_out | c1.valid_out | c2.valid_out\n    }\n}')
    renamed = edit(files[provider], 'out out_value:', 'out quantized:')
    files = files | {provider: edit(renamed, 'drive out_value =', 'drive quantized ='), top: entry}
    yield dict(current, name='port', files=files,
               rows=image_rows(300, bias=384, swap=True, extra=True))
    yield dict(base, name='restore')

"""Check every external sample, including intentional Z/X intervals."""

from hashlib import sha256

from ..r8.hardware.pins import BIT, MESSAGE, frames

BOOTS = [('interrupt', 9440), ('restart', 16000), ('repeat', 16000), ('short', 2000)]
PINS = ('uart_tx', 'gpio', 'wd_reset', 'done', 'fault')


def inspect(text):
    rows = iter(text.splitlines())
    report = {}
    count = 0
    for case, halves in BOOTS:
        def expect(step, row):
            nonlocal count
            got = next(rows, '')
            if len(got) != len(PINS):
                raise ValueError(f'{case} {step} missing pin sample {got!r}')
            for pin, a, b in zip(PINS, row, got):
                if a != b:
                    raise ValueError(f'{case} {step} {pin}: expected {a}, got {b}')
            count += 1

        for step, gpio in enumerate('z10z' + '0' * 16):
            expect(f'reset-{step}', '1' + gpio + '000')
        stuck = case == 'short'
        uart = ''
        for step in range(1, halves + 1):
            gpio = '0' if stuck or step < 429 or step > 462 else '1' if step < 461 else 'z'
            wd = int(257 <= step < 259)
            done = int(not stuck and step >= 9577)
            fault = int(stuck and step >= 687)
            # The receiver checks the complete byte stream below. Use the
            # measured line here so frame parsing remains independent of phase.
            row = next(rows, '')
            if not row or row[0] not in '01':
                raise ValueError(f'{case} {step} unknown or missing uart_tx')
            uart += row[0]
            expected = f'{row[0]}{gpio}{wd}{done}{fault}'
            if row != expected:
                raise ValueError(f'{case} {step} expected {expected}, got {row}')
            count += 1
            if not stuck and step in (430, 462):
                for pad in ('1x1' if step == 430 else '1z0'):
                    expect(step, '1' + pad + '000')
        if stuck:
            if '0' in uart:
                raise ValueError('unexpected transmission with GPIO stuck low')
            report[case] = dict(fault=687, observed=halves)
        elif case == 'interrupt':
            first = uart.find('0') + 1
            if first <= halves-BIT or uart[first-1:] != '0' * (halves-first+1):
                raise ValueError('reset did not interrupt the start bit')
            report[case] = dict(first=first, aborted_after=halves)
        else:
            starts, end = frames('1' + uart)
            if (starts[0] != report['interrupt']['first'] or starts[0] % 4 != 1
                    or starts != [starts[0] + i*10*BIT for i in range(len(MESSAGE))]
                    or halves-end+1 < 2400):
                raise ValueError(f'{case} inconsistent frame timing {starts}')
            report[case] = dict(starts=starts, message=MESSAGE.hex(), done=9577,
                                quiet=halves-end+1)
    if list(rows) != ['PASS']:
        raise ValueError('missing PASS or extra output')
    return dict(samples=count, boots=report, sha256=sha256(text.encode()).hexdigest())

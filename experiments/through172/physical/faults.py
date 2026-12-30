"""Exercise the negative verdicts on copies of real decoded artifacts."""
import json
import re

from experiments.stage33b.__main__ import run
from experiments.stage78lang import require
from .coverage import endpoints
from .device import DRIVERS, simulate


def pin_faults(work, design):
    source = (work/'decoded.v').read_text()
    # Removing an actual carry driver must fail the replacement for -D.
    carry = re.search(r'^assign (\w+) = /\* CARRY .*', source, re.M)
    require(carry, 'no decoded carry wire')
    (work/'missing.v').write_text(source[:carry.start()] + source[carry.end():])
    run(work, 'yosys', '-qp', DRIVERS.replace('decoded.v', 'missing.v'), status=1, log='missing.log')
    warning = (work/'missing.log').read_text()
    require(carry[1] in warning and 'has no driver' in warning, warning)
    # Keep the actual bitstream; reverse two package assignments only at the receiver.
    wrong = (work/'decode.pcf').read_text()
    wrong = re.sub(r'grant\[([04])\]', lambda m: f'grant[{4-int(m[1])}]', wrong)
    (work/'swap.pcf').write_text(wrong)
    decoded = run(work, 'icebox_vlog', '-d', 'ct256', '-c', '-p', 'swap.pcf', '-n', 'Chip',
                  'unpacked.asc')
    (work/'swap.v').write_text(decoded)
    try:
        simulate(work, design, 'swap', {})
    except ValueError as failure:
        message = str(failure)
        require('step=2 before.grant: expected=10000 got=00001' in message, message)
        return dict(undriven_carry=carry[1], swapped_grant=message)
    raise ValueError('swapped grant pins escaped')


def arc_fault(work):
    placed = json.loads((work/'placed.json').read_bytes())['modules']['top']
    report = json.loads((work/'timing.json').read_bytes())
    sdf = (work/'timing.sdf').read_text()
    arc = '(SETUPHOLD (negedge CEN)'
    try:
        endpoints(placed, report, sdf.replace(arc, '(removed', 1))
    except ValueError as failure:
        require(arc in str(failure), failure)
        return str(failure)
    raise ValueError('missing enable arc escaped')

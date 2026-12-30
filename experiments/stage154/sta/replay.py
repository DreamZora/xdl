"""Check the actual mapped modules using each corner's functional Liberty equations."""
import json
import sys
from pathlib import Path
from shutil import copyfile

from experiments.stage78lang import require
from experiments.stage78lang.replay import call
from experiments.syntax.verify_rtl import check_language, yosys_read
from .reference import DUT
from .endpoints import CORNERS


def compare(work, source, expected):
    mode = '-g2012' if source.endswith('.sv') else '-g2001'
    call(work, 'iverilog', mode, '-s', 'tb', '-o', 'sim', source, 'bench.v')
    rows = call(work, 'vvp', 'sim').splitlines()
    require(rows.pop() == 'PASS', source)
    for index, (want, got) in enumerate(zip(expected, rows, strict=True), 1):
        if want != got:
            return index, want, got
    return None


def run(work, libs, compiler):
    ref = []
    for line in (work / 'events.jsonl').read_text().splitlines():
        outputs = json.loads(line)['expect']
        ref.append(''.join('x'*n if outputs[k] is None else format(outputs[k], f'0{n}b')
                           for k, n in DUT.outputs.items()))
    for fmt in ['v', 'sv', 'rtlil', 'gates']:
        source = 'dut.' + fmt
        call(work, compiler, 'two_lane.xdl', '--lib', 'Toggle.xdl', '--emit', fmt, '-o', source)
        if fmt in ('v', 'sv'):
            check_language(work, fmt)
            load = f'{yosys_read(fmt)}; proc'
            raw = source
        else:
            load, raw = f'read_rtlil {source}', 'raw.v'
        call(work, 'yosys', '-qp', f'{load}; hierarchy -check -top two_lane; check -assert; '
             'write_verilog -noattr raw.v; synth -top two_lane -flatten -noabc; '
             'scc -expect 0; check -assert; write_verilog -noattr gates.v')
        for path in (raw, 'gates.v'):
            fault = compare(work, path, ref)
            require(not fault, (fmt, path, fault))
    for corner in CORNERS:
        copyfile(libs / f'sg13g2_stdcell_{corner}.lib', work / 'view.lib')
        for case in ('common', 'swapped'):
            call(work, 'yosys', '-qp', f'read_liberty -ignore_miss_func view.lib; '
                 f'read_verilog {case}/mapped.v; hierarchy -check -top two_lane; '
                 'check -assert; write_verilog -noattr model.v')
            fault = compare(work, 'model.v', ref)
            if case == 'common':
                require(not fault, (corner, fault))
            else:
                require(fault and fault[0] == 20 and fault[1][0] == '0' and fault[2][0] == '1',
                        (corner, fault))
    print('Four exports before/after synthesis and three mapped views: passed; swapped: event 20')


if __name__ == '__main__':
    run(*(Path(p) for p in sys.argv[1:]))

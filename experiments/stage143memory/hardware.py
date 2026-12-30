"""Give per-bit masked writes a separate process budget from small memories."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, compare, require, word
from experiments.stage91.widths.cost import FORMATS


def hardware(root, cmd, case):
    test = bench(case.inputs, case.outputs, case.top, len(case.rows))
    stimuli = ''.join(''.join(word(p[k], w) for k, w in case.inputs.items()) + '\n'
                      for p, _ in case.rows)

    def run(fmt):
        with TemporaryDirectory() as directory:
            work = Path(directory)
            source = 'dut.' + fmt
            (work/source).write_text(call(root, *cmd, '--emit', fmt, '--no-source-comments'))
            (work/'bench.v').write_text(test)
            (work/'rows.txt').write_text(stimuli)
            if fmt in ('sv', 'v'):
                language = '-g2012' if fmt == 'sv' else '-g2005'
                call(work, 'iverilog', language, '-s', case.top, '-tnull', source)
            # A 512-bit write masked at single-bit granularity generates 512
            # provisional write ports during Yosys process conversion.
            script = (f'{FORMATS[fmt]} {source}; hierarchy -check -top {case.top}; proc; '
                      'check -assert; write_verilog -noattr raw.v; synth -flatten -noabc; '
                      'check -assert; scc -expect 0; write_json cells.json; write_verilog -noattr mapped.v')
            subprocess.run(['yosys', '-qp', script], cwd=work, timeout=300, check=True)
            top = json.loads((work/'cells.json').read_bytes())['modules'][case.top]
            check_ports(top, case.inputs, case.outputs)
            for dut in (source if fmt in ('sv', 'v') else 'raw.v', 'mapped.v'):
                language = '-g2012' if dut.endswith('.sv') else '-g2005'
                call(work, 'iverilog', language, '-s', 'bench', '-o', 'sim', dut, 'bench.v')
                result = subprocess.run(['vvp', 'sim'], cwd=work, text=True, stdout=subprocess.PIPE,
                                        timeout=180, check=True)
                rows = [dict(zip(case.outputs, s.split(), strict=True)) for s in result.stdout.splitlines()]
                diff = compare(case.rows, rows)
                require(not diff, (case.name, fmt, dut, diff))
            return fmt, logic(top)

    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(run, FORMATS))

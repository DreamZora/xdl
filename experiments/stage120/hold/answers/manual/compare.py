"""Compare one model against the Verilog implementation on public.jsonl."""
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).parent
model = root / sys.argv[1]
vectors = root / 'public.jsonl'
rows = [json.loads(line)['inputs'] for line in vectors.read_text().splitlines()]
tb = """module test;
    reg clk, rst, put, restart;
    reg [5:0] sample;
    wire [5:0] level;
    wire changed;
    peak dut(.clk(clk), .rst(rst), .put(put), .restart(restart),
             .sample(sample), .level(level), .changed(changed));
    task tick;
        input r, p, s;
        input [5:0] value;
        begin
            rst = r; put = p; restart = s; sample = value;
            #1 $display("%0d %0d", level, changed);
            #1 clk = 1;
            #1 $display("%0d %0d", level, changed);
            #1 clk = 0;
        end
    endtask
    initial begin
        clk = 0;
"""
for row in rows:
    tb += '        tick({rst}, {put}, {restart}, {sample});\n'.format(**row)
tb += '        $finish(0);\n    end\nendmodule\n'
(root / 'tb.v').write_text(tb)
subprocess.run(['iverilog', '-g2005', '-s', 'test', '-o', root / 'sim',
                root / 'peak.v', root / 'tb.v'], check=True)
rtl = subprocess.check_output(['vvp', root / 'sim'], text=True).splitlines()
xdl = subprocess.check_output(['target/engineering/base', model, '--sim', vectors], text=True)
records = [json.loads(line) for line in xdl.splitlines()]
summary = records.pop()
assert summary['status'] == 'ok' and summary['samples'] == len(records) == len(rows)
assert len(rtl) == 2 * len(rows)
count = 0
for n, record in enumerate(records, 1):
    assert record['sample'] == n
    for i, phase in enumerate(('before', 'after')):
        expected = rtl[2*(n-1) + i].split()
        assert len(expected) == 2
        if n == 1 and phase == 'before':
            assert record[phase] is None and expected == ['x', 'x']
            continue
        for signal, value in zip(('level', 'changed'), expected):
            actual = record[phase][signal]
            if str(actual) != value:
                sys.exit(f'{model}: sample={n} {phase} {signal} XDL={actual} RTL={value}')
            count += 1
print(f'{model}: {len(records)} samples, {count} values matched')

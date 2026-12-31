"""Stage 91. Replay substitutions on selected public examples only."""
import argparse
import hashlib
import json
from collections import Counter, deque
from pathlib import Path
import re
import subprocess
import tempfile

from ...example_history import ROOT as HISTORY
from ...legacy_patch import release_tree

SAMPLE = """ahb axi_lite conv dma dsp fft interconnect interrupts irq_scale mac
mac_frames mcu n4a n4b n5 noc r7 r8 rle rle_fifo rv32 sortnet tiny_tpu uart video window""".split()
EXAMPLES = HISTORY / 'examples'
SOURCES = dict(slot='noc/Slot', uart='fifo2/next', rle='storage/fifo',
               fft='fft/Narrow8', conv='conv/Quant', pair='fft/Butterfly8')
CALLERS = dict(slot=('noc/Fabric', 'noc/Merge'), uart=('uart/UartTx',),
               rle=('rle_fifo/BufferedRle', 'rle/Rle'), fft=('fft/Fft4', 'fft/Butterfly8'),
               conv=('conv/Writeback',), pair=('fft/Fft4',))
TRIAL = HISTORY / 'experiments/stdlib'
REJECT = {
    ('slot', 'raw'): 'E_MISMATCH: sample 3 phase=after signal=packet expected=0 actual=1445',
    ('conv', 'narrow'): 'E_CONSTRAINT: W <= 13 failed (26 <= 13)',
}


def scan():
    paths = [p for name in SAMPLE for p in (EXAMPLES / name).rglob('*.xdl')]
    paths.extend(EXAMPLES / (SOURCES[k] + '.xdl') for k in ('uart', 'rle'))
    digest = hashlib.sha256()
    counts = Counter()
    words = 'module import inst sync reg ram port struct enum fn for if interface'
    for p in sorted(paths):
        digest.update(str(p.relative_to(HISTORY)).encode() + b'\0' + p.read_bytes() + b'\0')
        lines = re.sub('//.*', '', p.read_text())
        for word in words.split():
            counts[word] += len(re.findall(r'^\s*' + word + r'\s+', lines, re.M))
    return dict(files=len(paths), sha256=digest.hexdigest(), line_starts=counts)


def variants(name, src, *, narrow_member="XNarrow"):
    yield 'original', src, None
    if name == 'pair':
        narrow = (EXAMPLES / 'fft/Narrow8.xdl').read_text()
        expr = narrow[narrow.index('    let floor_half'):narrow.index('    drive result')]
        result = narrow.split('drive result = ')[1].splitlines()[0]
        pre = src[:src.index('    let x')]
        function = """    struct Bounded { result: uint[8], clipped: bit }
    fn narrow(value: uint[9], halve: bit) -> Bounded {
"""
        function += ''.join('    ' + line.replace('half ?', 'halve ?') + '\n'
                            for line in expr.splitlines())
        function += f'        return Bounded(result = {result}, clipped = overflow)\n    }}\n'
        calls = src[src.index('    let x'):].replace('inst ', 'let ').replace(
            'Narrow8(value = ', 'narrow(').replace(', half = half)', ', half)')
        yield 'local_fn', pre + function + calls, None
    elif name == 'slot':
        pre = 'import std.flow as Lib\n' + src[:src.index('        reg full')]
        body = pre + """        inst buf = Lib.XStored[W = 12](clk = clk, rst = rst,
            valid_in = offer, data_in = data, ready_out = ready)
        drive space = buf.ready_in
        drive active = buf.valid_out
        drive packet = buf.valid_out ? buf.data_out : 0
    }
}
"""
        yield 'qualified', body, 'stdlib'
        yield 'raw', body.replace('buf.valid_out ? buf.data_out : 0', 'buf.data_out'), 'stdlib'
    elif name in ('uart', 'rle'):
        pre = 'import std.storage as Lib\n' + src[:src.index('        reg')]
        depth = 'D' if name == 'rle' else '2'
        body = pre + f"""        inst buf = Lib.XFifo[W = W, D = {depth}](clk = clk, rst = rst,
            valid_in = valid_in, data_in = data_in, ready_out = ready_out)
        drive ready_in = buf.ready_in
        drive valid_out = buf.valid_out
        drive data_out = buf.data_out
"""
        if name == 'rle':
            body += '        drive used = buf.used\n'
        yield 'trial', body + '    }\n}\n', TRIAL
    else:
        pre = 'import std.numeric as Lib\n'
        if name == 'fft':
            tail = """    drive result = sat.saturated
    drive clipped = sat.clipped
}
"""
            rounded = pre + src[:src.index('    let floor_half')] + """    inst rnd = Lib.XRoundEven[W = 9, F = 1](data_in = value)
    let rounded = half ? rnd.rounded : value
"""
            width = 9
        else:
            tail = '    drive q = sat.saturated\n}\n'
            rounded = pre + src[:src.index('    // floor')] + """    inst rnd = Lib.XRoundEven[W = 34, F = 8](data_in = scaled)
    let rounded = rnd.rounded
"""
            width = 26
        def narrow(member, w):
            return f'    inst sat = Lib.{member}[W = {w}, N = 8](data_in = rounded)\n' + tail
        yield 'narrow', pre + src[:src.index('    let negative')] + narrow(narrow_member, width), 'stdlib'
        yield 'trial', rounded + narrow('XNarrow', 9 if name == 'fft' else 27), TRIAL


def streaming(name):
    depth, width = dict(slot=(1, 12), uart=(2, 8), rle=(3, 17))[name]
    queue = deque()
    # Transactions stay offered until accepted or reset.
    held = False
    data = 0x5a5 & ((1 << width) - 1)
    for i in range(256):
        rst = int(i in (0, 61, 111, 199))
        ready = int(i == 2 or (i > 9 and i % 11 not in (2, 3, 4, 5)))
        valid = int(held or i == 1 or (i > 2 and i % 13 not in (8, 9, 10, 11)))
        inputs = dict(rst=rst, valid_in=valid, data_in=data, ready_out=ready)
        if name == 'slot':
            inputs = dict(rst=rst, offer=valid, data=data, ready=ready)

        def outputs():
            space = int(len(queue) < depth or ready)
            active = int(bool(queue))
            front = queue[0] if active else 0
            if name == 'slot':
                return dict(space=space, active=active, packet=front)
            out = dict(ready_in=space, valid_out=active, data_out=front)
            if name == 'rle':
                out.update(used=len(queue))
            return out

        before = outputs()
        if rst:
            queue.clear()
            held = False
        else:
            if ready and queue:
                queue.popleft()
            held = valid and len(queue) == depth
            if valid and not held:
                queue.append(data)
                data = (data + 0x12345) & ((1 << width) - 1)
        row = dict(inputs=inputs, expect=outputs())
        if i:
            row['before'] = before
        yield row


def arithmetic(name):
    if name == 'pair':
        for a in range(-128, 128, 7):
            for b in (-128, -127, -1, 0, 1, 126, 127):
                for half in (0, 1):
                    raw = [round(v / (1 << half)) for v in (a + b, a - b)]
                    pair = [min(127, max(-128, v)) for v in raw]
                    yield dict(inputs=dict(a=a & 255, b=b & 255, half=half),
                               expect=dict(plus=pair[0] & 255, minus=pair[1] & 255,
                                           clipped=int(raw != pair)))
    elif name == 'fft':
        for value in range(-256, 256):
            for half in (0, 1):
                result = round(value / (1 << half))
                clipped = min(127, max(-128, result))
                yield dict(inputs=dict(value=value & 511, half=half),
                           expect=dict(result=clipped & 255, clipped=int(clipped != result)))
    else:
        for lane, bias in enumerate((128, -128, 127, -127, 0, 0, 0, 0)):
            for value in [-(1 << 31), (1 << 31) - 1, *range(-11200 - bias, 11201 - bias, 8)]:
                result = round((value + bias) * 3 / 256)
                yield dict(inputs=dict(value=value & 0xffffffff, lane=lane),
                           expect=dict(q=min(127, max(-128, result)) & 255))


def yosys(work, commands):
    proc = subprocess.run(['yosys', '-p', commands], cwd=work, capture_output=True,
                          text=True, timeout=60)
    if proc.returncode:
        raise ValueError(proc.stderr + proc.stdout[-1500:])
    return proc.stdout


def measure(work, tag, top, combinational):
    yosys(work, f'read_verilog {tag}.v; synth -flatten -top {top} -noabc; write_json cells.json')
    cells = json.loads((work / 'cells.json').read_text())['modules'][top]['cells']
    types = [cell['type'] for cell in cells.values() if cell['type'] != '$scopeinfo']
    result = dict(cells=len(types), flip_flops=sum('DFF' in kind for kind in types))
    if combinational and tag != 'original':
        def load(label, alias):
            return (f'read_verilog {label}.v; hierarchy -top {top}; proc; flatten; opt; '
                    f'rename {top} {alias}; ')
        log = yosys(work, load('original', 'gold') + 'design -stash reference; ' +
                    load(tag, 'gate') + 'design -copy-from reference gold; '
                    'miter -equiv -flatten gold gate miter; sat -verify -prove trigger 0 miter')
        if 'SAT proof finished - no model found: SUCCESS!' not in log:
            raise ValueError(log[-500:])
        result['sat_equivalent'] = True
    return result


def check_log(stdout, expected):
    summary = json.loads(stdout.splitlines()[-1])
    if summary != dict(checked=expected, engine='interpreter', samples=expected, status='ok'):
        raise ValueError(summary)


def caller(compiler, work, name, path, libs):
    top, *deps = CALLERS[name]
    command = [compiler, EXAMPLES / f'{top}.xdl', '--lib', path]
    for dep in deps:
        command.extend(['--lib', EXAMPLES / f'{dep}.xdl'])
    command.extend(libs)
    (work / 'caller.v').write_bytes(subprocess.check_output(command + ['--emit', 'v'], timeout=60))
    metrics = measure(work, 'caller', Path(top).name, False)
    if name == 'uart':
        log = subprocess.check_output(command + ['--sim', EXAMPLES / 'uart/short.jsonl'], timeout=60)
        check_log(log, 33)
        metrics['short_vectors'] = 33
    return metrics


def replay(compiler, work, name, tree):
    src = (EXAMPLES / (SOURCES[name] + '.xdl')).read_text()
    if name == 'rle':
        trial = Path(TRIAL, 'trial/XFifo.xdl').read_text()
        if trial != src.replace('module Fifo[', 'module XFifo['):
            raise ValueError('revisit shared implementation')
    combinational = name in ('fft', 'conv', 'pair')
    rows = list(arithmetic(name) if combinational else streaming(name))
    vectors = work / 'test.jsonl'
    vectors.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    result = dict(rows=len(rows), vectors_sha256=hashlib.sha256(vectors.read_bytes()).hexdigest())
    for tag, text, root in variants(name, src):
        path = work / 'test.xdl'
        path.write_text(text)
        cmd = [compiler, str(path)]
        if root == 'stdlib':
            root = tree / root
        libs = ['--library-root', root] if root else []
        if name == 'pair' and tag == 'original':
            libs = ['--lib', EXAMPLES / 'fft/Narrow8.xdl']
        cmd.extend(libs)
        if name == 'rle':
            cmd.extend(['-P', 'W=17', '-P', 'D=3'])
        proc = subprocess.run(cmd + ['--sim', vectors], text=True, capture_output=True, timeout=60)
        if (name, tag) in REJECT:
            message = REJECT[name, tag]
            if not proc.returncode or message not in proc.stderr:
                raise ValueError('expected ' + message + ', got ' + proc.stderr)
            result[tag] = dict(diagnostic=message)
            continue
        if proc.returncode:
            raise ValueError(proc.stderr[:1000] + proc.stdout[-500:])
        check_log(proc.stdout, len(rows))
        verilog = subprocess.check_output(cmd + ['--emit', 'v'], timeout=60)
        (work / f'{tag}.v').write_bytes(verilog)
        top = re.search(r'\bmodule\s+(\w+)', src)[1]
        result[tag] = measure(work, tag, top, combinational)
        result[tag]['caller'] = caller(compiler, work, name, path, libs)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', type=Path, required=True)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    result = dict(scan=scan(), compiler_sha256=hashlib.sha256(args.compiler.read_bytes()).hexdigest(),
                  yosys=subprocess.check_output(['yosys', '--version'], text=True).strip())
    with tempfile.TemporaryDirectory() as work, release_tree() as tree:
        for name in SOURCES:
            result[name] = replay(args.compiler, Path(work), name, tree)
    output = json.dumps(result, indent=2, sort_keys=True) + '\n'
    if args.out:
        args.out.write_text(output)
    else:
        print(output)


if __name__ == '__main__':
    main()

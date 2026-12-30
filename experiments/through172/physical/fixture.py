"""A fixed HX8K socket. Wide designs are loaded in pieces without advancing a DUT clock."""
from dataclasses import dataclass

from experiments.verified_system.check import INPUT, OUTPUT
from experiments.stage78lang import require


@dataclass
class Design:
    top: str
    clocks: tuple
    inputs: dict  # excludes the clocks
    outputs: dict
    rows: list  # (input, expected after, expected before); None skips a phase
    reset: str = 'rst'
    parameters: str = ''  # actual SV instance parameter list, if any
    synchronizers: int = 0

    @property
    def instance(self):
        return f'{self.top} {self.parameters} dut(' + ', '.join(
            f'.{k}({k})' for k in self.ports | self.outputs) + ');'

    @property
    def ports(self):
        return dict.fromkeys(self.clocks, 1) | self.inputs

    @property
    def events(self):
        return all(k in self.rows[0][0] for k in self.clocks)

    def pins(self, work):
        data = {k: w for k, w in self.inputs.items() if k != self.reset}
        ni, no = sum(data.values()), sum(self.outputs.values())
        require(1 <= len(self.clocks) <= 2 and self.inputs[self.reset] == 1, self.ports)
        require(set(self.clocks).isdisjoint(self.inputs), self.ports)
        require(set(self.ports).isdisjoint(self.outputs), self.ports)
        # Reserve the second clock pin even for the single-clock baseline.
        names = dict(zip(self.clocks, range(2)))
        names[self.reset] = 2
        wrapped = ni + no > 93
        if wrapped:
            require(max(ni, no) <= 512, (ni, no))
            names.update(load=3, **bits('page', 4, 4), **bits('drive', 32, 8),
                         **bits('probe', 32, 40))
        else:
            origin = 3
            for name, width in data.items():
                names.update(bits(name, width, origin))
                origin += width
            origin = 96 - no
            for name, width in self.outputs.items():
                names.update(bits(name, width, origin))
                origin += width
        board, decoder = [], []
        pins = INPUT + OUTPUT
        require(len(names) == len(set(names.values())) <= len(pins), names)
        for label, index in names.items():
            board.append(f'set_io {label} {pins[index]}\n')
            # Decode scalar ports as one-bit buses (icebox_vlog -c).
            bus = label if '[' in label else label + '[0]'
            decoder.append(f'set_io {bus} {pins[index]}\n')
        (work/'board.pcf').write_text(''.join(board))
        (work/'decode.pcf').write_text(''.join(decoder))
        shell = [f'input {k}' for k in (*self.clocks, self.reset)]
        if wrapped:
            shell.extend(('input load', 'input [3:0] page', 'input [31:0] drive', 'output [31:0] probe'))
        else:
            shell.extend(f'input {decl(k, w)}' for k, w in data.items())
            shell.extend(f'output {decl(k, w)}' for k, w in self.outputs.items())
        module = ['module Chip(' + ', '.join(shell) + ');']
        if wrapped:
            module.extend(f'wire {decl(k, w)};' for k, w in (data | self.outputs).items())
            # Appended ports occupy upper pages. Existing pin and page numbers stay fixed.
            module.extend([f'reg [{ni-1}:0] saved;', f'wire [{no-1}:0] result;',
                           f'assign {cat(reversed(data))} = saved;',
                           f'assign result = {cat(reversed(self.outputs))};',
                           'assign probe = result >> (32 * page);'])
            for lane in range(0, ni, 32):
                width = min(32, ni-lane)
                module.append(f"always @(posedge load) if (page == 4'd{lane//32})"
                              f" saved[{lane} +: {width}] <= drive[{width-1}:0];")
        module.append(self.instance)
        (work/'socket.v').write_text('\n'.join(module + ['endmodule', '']))
        self.bench(work, data, wrapped)
        return dict(pins=len(names), data_in=ni, data_out=no, loader_bits=ni if wrapped else 0)

    def bench(self, work, data, wrapped):
        ni, no = sum(data.values()), sum(self.outputs.values())
        tb = ['module tb;', 'integer i, j, fd;', f'reg [{sum(self.ports.values())-1}:0] stimulus;']
        tb.extend(f'reg {decl(k, w)};' for k, w in self.ports.items())
        tb.extend(f'reg edge_{k};' for k in self.clocks)
        tb.extend(f'wire {decl(k, w)};' for k, w in self.outputs.items())
        pins = [*self.clocks, self.reset]
        if wrapped:
            pins.extend(('load', 'drive', 'probe', 'page'))
            tb.extend(['reg load;', 'reg [3:0] page;', 'reg [31:0] drive;', 'wire [31:0] probe;',
                       f'wire [{ni-1}:0] controls;', f'assign controls = {cat(reversed(data))};',
                       'reg [31:0] prior [0:15], wanted;',
                       f'reg [{(no+31)//32*32-1}:0] sampled;',
                       f'assign {cat(reversed(self.outputs))} = sampled[{no-1}:0];'])
        else:
            pins.extend([*data, *self.outputs])
        tb.append('Chip uut(' + ', '.join(f'.{k}({k})' for k in pins) + ');')
        tb.append('task observe; begin')
        if wrapped:
            tb.append(f'for(j = 0; j < {(no+31)//32}; j = j+1) begin'
                      ' page = j; #2; sampled[j*32 +: 32] = probe; end')
        tb.extend([f'#1 $display("%0d %b", i, {cat(self.outputs)});', 'end endtask', 'initial begin',
                   'fd = $fopen("drive.txt", "r");', f'{cat(self.clocks)} = 0;',
                   f'{self.reset} = 0;', 'i = 0;'])
        if wrapped:
            tb.append('load = 0;')
        vector = cat([*self.inputs, *('edge_' + c for c in self.clocks)])
        tb.extend(['#3;', 'while ($fscanf(fd, "%b", stimulus) == 1) begin',
                   f'{vector} = stimulus;', 'i = i+1; #2;'])
        if wrapped:
            tb.append(f'for(j = 0; j < {(ni+31)//32}; j = j+1) begin'
                      ' wanted = controls >> (32*j); if(prior[j] !== wanted) begin'
                      ' page = j; drive = wanted; prior[j] = drive;'
                      ' #1 load = 1; #1 load = 0; #1; end end')
        # Explicit event calendars already have a separate low-level sample.
        if not self.events:
            tb.append('observe;')
        tb.extend([cat(self.clocks) + ' <= ' + cat(['edge_' + c for c in self.clocks]) + ';',
                   '#3; observe;'])
        if not self.events:
            tb.append(cat(self.clocks) + ' = 0; #2;')
        tb.extend(['end', '$display("END %0d", i);', '$finish(0);', 'end', 'endmodule', ''])
        (work/'bench.v').write_text('\n'.join(tb))
        with (work/'drive.txt').open('w') as file:
            for values, _, pre in self.rows:
                require(not self.events or pre is None, 'separate input event required')
                require(values.keys() == (self.ports if self.events else self.inputs).keys(), values)
                line = ''.join(f'{values.get(k, 1):0{w}b}' for k, w in
                               (self.inputs | dict.fromkeys(self.clocks, 1)).items())
                require(len(line) == sum(self.ports.values()) and set(line) <= {'0', '1'}, values)
                file.write(line + '\n')

    def verify(self, stage, trace):
        lines = trace.splitlines()
        phases = ('event',) if self.events else ('before', 'after')
        require(len(lines) == len(phases) * len(self.rows) + 1 and lines.pop() == f'END {len(self.rows)}',
                (stage, 'incomplete trace', lines[-1:]))
        total = 0
        samples = iter(lines)
        for index, (_, post, pre) in enumerate(self.rows):
            for label in phases:
                expected = pre if label == 'before' else post
                tick, value = next(samples).split()
                require(int(tick) == index+1 and len(value) == sum(self.outputs.values()), (tick, value))
                if expected is None:
                    continue
                require(expected and expected.keys() <= self.outputs.keys(), expected)
                total += 1
                pos = 0
                for port, width in self.outputs.items():
                    actual = value[pos:pos+width]
                    pos += width
                    if port in expected:
                        want = f'{expected[port]:0{width}b}'
                        if actual != want:
                            raise ValueError(f'{stage} step={tick} {label}.{port}: expected={want} got={actual}')
        require(total > 0, 'empty waveform')
        return total


def bits(name, width, start):
    return {name if width == 1 else f'{name}[{i}]': start + i for i in range(width)}


def decl(name, width):
    return name if width == 1 else f'[{width-1}:0] {name}'


def cat(names):
    return '{' + ', '.join(names) + '}'

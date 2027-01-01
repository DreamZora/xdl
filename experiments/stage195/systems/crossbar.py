"""Host fixture author: one reusable device independent of the circuit and board."""
import json

from experiments.evidence_output import save_report


def generate(folder, omit_hold=False):
    folder.mkdir()
    # LSB-first image: enables, clock branches, table blocks (enable + 16
    # rows), then a bit per crosspoint in source-major order.
    src = [f"i{i}" for i in range(4)] + [f"f{i}" for i in range(20)] + [f"l{i}" for i in range(112)]
    dst = ([f"o{i}" for i in range(22)] + [f"d{i}" for i in range(20)]
           + [f"x{i}_{j}" for i in range(112) for j in range(4)])
    taps = [f"c{i}" for i in range(20)]
    wires = ["osc", *src, *dst, *taps]
    resources = ["osc", *src, *dst[:22]]
    base = 40 + 17 * 112
    bits = base + len(src) * len(dst)
    lines = [f"""schema = 2
part = "crossbar"
package = "pads27"
revision = "grid-1"
requires = ["logic", "register", "routing", "pools", "scenarios"]
bits = {bits}
resources = {json.dumps(resources)}
wires = {json.dumps(wires)}

[pools]
registers = 20
tables = 112

[recipe]
order = "lsb"
crc = "ccitt_false"
frames = [{{source = [0, {bits // 8}]}}]

[modes.reference]
role = "clock"
output = "O"

[modes.source]
role = "input"
output = "O"

[modes.sink]
role = "output"
input = "I"

[modes.store]
role = "register"
clock = "CLK"
input = "D"
output = "Q"
edge = "rising"

[modes.table]
role = "logic"
inputs = ["I0","I1","I2","I3"]
output = "O"
nodes = [{{name="y",op="table",address=["I0","I1","I2","I3"],start=0}}]
result = "y"
"""]

    def site(name, mode, x, y, pins, extra):
        lines.append(f'''[[sites]]
name = "{name}"
mode = "{mode}"
x = {x}
y = {y}
resources = ["{name}"]
pins = {{{pins}}}
{extra}''')

    def enable(bit):
        return f"writes = [{{bit={bit},value=true}}]"

    site("osc", "reference", 0, 0, 'O="osc"', 'pad="clk"')
    for i in range(4):
        site(f"i{i}", "source", 0, i + 1, f'O="i{i}"', f'pad="in{i}"')
    for i in range(22):
        site(f"o{i}", "sink", 15, i % 8, f'I="o{i}"', f'pad="out{i}"')
    for i in range(20):
        site(f"f{i}", "store", 3 + i % 10, 3 + i // 10,
             f'CLK="c{i}", D="d{i}", Q="f{i}"', enable(i) + "\nclaims={registers=1}")
    for i in range(112):
        inputs = ", ".join(f'I{p}="x{i}_{p}"' for p in range(4))
        bit = 40 + i * 17
        site(f"l{i}", "table", 1 + i % 14, i // 14, f'{inputs}, O="l{i}"',
             enable(bit) + f"\nbase={bit + 1}\nclaims={{tables=1}}")

    delays = []

    def switch(a, b, bit, early, late):
        lines.append(f'[[switches]]\nname="s{bit}"\nfrom="{a}"\nto="{b}"\n' + enable(bit))
        delays.append(f"s{bit}=[{early},{late}]")

    for i, tap in enumerate(taps):
        switch("osc", tap, 20 + i, 2, 6)
    for i, source in enumerate(src):
        for j, dest in enumerate(dst):
            # Long crosspoints have higher late delay. All records are
            # independent of net names, truth values and the selected pins.
            switch(source, dest, base + i * len(dst) + j, 20, 800 + 100 * (abs(i - j) % 13))
    lines.append("""[scenarios]
source="synthetic crossbar, integer ps"
hold_scale_ps=10
pulse_scale_ps=10

[scenarios.corners.grid.cells]
reference.comb.PAD.O=[8,12]
source.comb.PAD.O=[10,20]
sink.comb.I.PAD=[10,20]
store.setup.D=12
store.tcq.Q=[10,100]
store.pulse.CLK=[20,30]
table.comb.I0.O=[20,4400]
table.comb.I1.O=[20,2100]
table.comb.I2.O=[20,1800]
table.comb.I3.O=[20,500]""")
    if not omit_hold:
        lines.append("store.hold.D=5")
    lines.append("[scenarios.corners.grid.switches]")
    save_report(folder / "device.toml", "\n".join([*lines, *delays]) + "\n")


def board(width):
    ports = ["ready", "pending", "tag", *(f"total[{i}]" for i in range(width))]
    pins = {"clk": "clk", "rst": "in0", "valid": "in1", "data": "in2", "go": "in3"}
    pins.update((p, f"out{i}") for i, p in enumerate(ports))
    return dict(part="crossbar", package="pads27", pins=pins)

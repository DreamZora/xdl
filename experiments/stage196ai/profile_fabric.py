"""Ten independent positions, one combinational output pair. No policy in device data."""
import json

PINS = dict(a="1", b="2", clk="3", l="4", r="5")
PACKAGE = "pads12"
SLOTS = tuple(f"seat{i}" for i in range(10))
PADS = (*PINS, *(f"aux{i}" for i in range(3, 10)))


def top(task, period=1000):
    return f"""module pair(in a: bit, in b: bit, in clk: clock, out l: bit, out r: bit) {{
    timing {{
        clock clk = period({period}ps)
        input a relative rising(clk) min 0ps max 0ps
        input b relative rising(clk) min 0ps max 0ps
        output l relative rising(clk) min 0ps max 0ps
        output r relative rising(clk) min 0ps max 0ps
    }}
    let result = {task.expr}
    drive l = result
    drive r = result
}}
"""


def part(task):
    return "strand_" + task.name.lower()


def pins(task, package=PACKAGE):
    return json.dumps(dict(part=part(task), package=package, pins=PINS)) + "\n"


def device(task, gap=False):
    # Each wire delay includes the 10 ps pad at its external end. The native
    # model requires separate, strictly positive measurements on both arcs.
    wires = [*PADS, *(f"{pin}{i}" for i in range(10) for pin in "xyz")]
    rows = [f'''schema = 2
part = "{part(task)}"
package = "{PACKAGE}"
revision = "r1"
requires = ["logic", "routing", "pools", "timing", "scenarios"]
timing_source = "integer ps"
bits = 80
resources = {json.dumps([*PADS, *SLOTS])}
wires = {json.dumps(wires)}

[pools]
positions = 10

[recipe]
order = "lsb"
crc = "ccitt_false"
frames = [{{source = [0, 10]}}]

[modes.source]
role = "input"
output = "drive"
arcs = [{{kind = "comb", from = "PAD", to = "drive", delay_ps = 10}}]

[modes.reference]
role = "clock"
output = "ref"
arcs = [{{kind = "comb", from = "PAD", to = "ref", delay_ps = 10}}]

[modes.sink]
role = "output"
input = "receive"
arcs = [{{kind = "comb", from = "receive", to = "PAD", delay_ps = 10}}]

[modes.table2]
role = "logic"
inputs = ["x", "y"]
output = "z"
result = "v"
nodes = [{{name = "v", op = "table", address = ["x", "y"], start = 0}}]
arcs = [
    {{kind = "comb", from = "x", to = "z", delay_ps = 120}},
    {{kind = "comb", from = "y", to = "z", delay_ps = 120}},
]
''']
    for i, label in enumerate(PADS):
        mode, pin = ("source", "drive") if i < 2 else (
            ("reference", "ref") if i == 2 else ("sink", "receive"))
        rows.append(f'''[[sites]]
name = "pad_{label}"
mode = "{mode}"
pad = "{i + 1}"
x = {0 if i < 3 else 2}
y = {i}
resources = ["{label}"]
pins = {{{pin} = "{label}"}}
''')
    for i, slot in enumerate(SLOTS):
        rows.append(f'''[[sites]]
name = "{slot}"
mode = "table2"
x = 1
y = {i}
resources = ["{slot}"]
claims = {{positions = 1}}
base = {8 * i}
pins = {{x = "x{i}", y = "y{i}", z = "z{i}"}}
''')

    delays = []

    def edge(name, src, dest, ps, bit):
        rows.append(f'''[[switches]]
name = "{name}"
from = "{src}"
to = "{dest}"
delay_ps = {ps}
writes = [{{bit = {bit}, value = true}}]
''')
        delays.append(f"{name} = [{ps}, {ps}]")

    for i in range(10):
        edge(f"a{i}", "a", f"x{i}", 30, 8 * i + 6)
        edge(f"b{i}", "b", f"y{i}", 30, 8 * i + 7)
        delay = (task.shared if i == 0 else task.dual) - 170
        if i in (0, 1):
            edge(f"l{i}", f"z{i}", "l", delay, 8 * i + 4)
        if i in (0, 2):
            edge(f"r{i}", f"z{i}", "r", delay, 8 * i + 5)
        if i >= 3:
            edge(f"aux{i}", f"z{i}", f"aux{i}", delay, 8 * i + 4)

    # Remove the shared input measurement in the corner, retaining the
    # legacy maximum to catch accidental fallback to an estimate.
    rows.append('''[scenarios]
source = "fixed propagation, ps"
hold_scale_ps = 1
pulse_scale_ps = 1

[scenarios.corners.nominal.cells.reference]
comb = {PAD = {ref = [10, 10]}}

[scenarios.corners.nominal.cells.sink]
comb = {receive = {PAD = [10, 10]}}

[scenarios.corners.nominal.cells.table2]
comb = {x = {z = [120, 120]}, y = {z = [120, 120]}}
''')
    if not gap:
        rows.append('''[scenarios.corners.nominal.cells.source]
comb = {PAD = {drive = [10, 10]}}
''')
    rows.extend(["[scenarios.corners.nominal.switches]", *delays])
    return "\n".join(rows) + "\n"


def inputs(task, files):
    return {"part/device.toml": device(task), "pins.json": pins(task),
            **{path.removesuffix("xumi.toml") + "pair.xum": top(task) for path in files}}


def put(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(content, encoding="utf-8")

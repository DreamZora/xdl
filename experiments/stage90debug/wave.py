"""Read settled values on both sides of each Capture edge from Icarus VCD."""
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import encoded


def simulate(work, verilog, rows, ivl):
    (work/"design.v").write_text(verilog)
    pins = ("rst", "valid_in", "sample", "profile", "ready_out")
    with (work/"inputs.mem").open("w") as data:
        for row in rows:
            print("".join(f"{row['inputs'][k]:0{w}b}" for k, w in zip(pins, (1, 1, 8, 2, 1))),
                  file=data)
    (work/"tb.v").write_text(f"""`timescale 1ns/1ns
module tb;
  reg clk, rst, valid_in, ready_out;
  reg [7:0] sample;
  reg [1:0] profile;
  wire ready_in, valid_out;
  wire [17:0] record_out;
  wire [7:0] position;
  reg [12:0] patterns [1:{len(rows)}];
  integer i;
  Capture dut(clk, rst, valid_in, sample, profile, ready_out, ready_in, valid_out, record_out, position);
  initial begin
    $dumpfile("wave.vcd");
    $dumpvars(0, dut);
    $readmemb("inputs.mem", patterns);
    clk = 0;
    for (i = 1; i <= {len(rows)}; i = i+1) begin
      {{rst, valid_in, sample, profile, ready_out}} = patterns[i];
      #2 clk = 1;
      #2 clk = 0;
      #1;
    end
  end
endmodule
""")
    compiler = ["iverilog", "-g2005"] + (["-B", ivl] if ivl else [])
    runner = ["vvp"] + (["-M", ivl] if ivl else [])
    for command in ([*compiler, "-o", "test", "design.v", "tb.v"], [*runner, "test"]):
        proc = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=15)
        require(not proc.returncode and not proc.stderr, (command, proc.stderr, proc.stdout))


def bindings(netmap, names):
    """Map each logical segment to its declared Verilog spelling, including escaped buf."""
    def spelling(item):
        return item["v"]["name"].removeprefix("\\").rstrip()

    result = {}
    for name in names:
        path, *children, signal = name.split(".")
        require(netmap["top"] == path == "Capture", name)
        unit = netmap["definitions"][netmap["paths"][path]]
        scope = ["tb", "dut"]
        for child in children:
            instance = unit["instances"][child]
            path += "." + child
            require(instance["definition"] == netmap["paths"][path], path)
            unit = netmap["definitions"][instance["definition"]]
            scope.append(spelling(instance))
        pin = unit["signals"][signal]
        result[name] = ((*scope, spelling(pin)), pin["msb"] - pin["lsb"] + 1)
    require(len({path for path, _ in result.values()}) == len(result), "duplicate wave path")
    return result


def samples(lines, requested, count):
    """Only the declarations, scalar/vector changes and clock schedule of this testbench."""
    scopes, declarations = [], {}
    lines = iter(lines)
    for line in lines:
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "$scope":
            scopes.append(fields[2].removeprefix("\\"))
        elif fields[0] == "$upscope":
            scopes.pop()
        elif fields[0] == "$var":
            path = (*scopes, fields[4].removeprefix("\\"))
            require(path not in declarations, ("duplicate VCD signal", path))
            declarations[path] = fields[3], int(fields[2])
        elif fields[0] == "$enddefinitions":
            break
    else:
        raise ValueError("incomplete VCD header")
    ids = {}
    for name, (path, width) in requested.items():
        require(path in declarations and declarations[path][1] == width, (name, path, width))
        ids[name] = declarations[path][0]

    # Several ports may share an identifier. Apply all changes at the rising
    # timestamp (including nonblocking assignments) before reading after.
    values = {}

    def snapshot():
        result = {}
        for name, code in ids.items():
            bits = values.get(code, "")
            require(0 < len(bits) <= requested[name][1] and set(bits) <= {"0", "1"},
                    ("missing or unknown", stamp, name, bits))
            result[name] = int(bits, 2)
        return result

    clock = iter([(0, "0")] + [(start + dt, bit) for start in range(0, count*5, 5)
                              for dt, bit in ((2, "1"), (4, "0"))])
    stamp = -1
    for raw in lines:
        line = raw.strip()
        if line.startswith("#"):
            if stamp >= 2 and stamp % 5 == 2:
                yield snapshot()
            tick = int(line[1:])
            require(stamp < tick and tick % 5 in (0, 2, 4), ("unexpected VCD timestamp", tick))
            stamp = tick
            if stamp > 2 and stamp % 5 == 2:
                yield snapshot()  # skip the first pre-reset state
        elif line and not line.startswith("$"):
            bits, code = line[1:].split() if line.startswith("b") else (line[0], line[1:])
            if code == ids["Capture.clk"]:
                require(next(clock, None) == (stamp, bits), ("clock", stamp, bits))
            values[code] = bits
    require(stamp == count*5 and next(clock, None) is None, "incomplete VCD")


def replay(root: Path, artifacts: dict, rows: list[dict], ivl: Path | None, *, strict: bool) -> dict:
    """Compare every observed phase to the queue model and the independent ROM thresholds."""
    inputs = ["Capture." + pin for pin in ("rst", "valid_in", "sample", "profile", "ready_out")]
    outputs = ["Capture." + pin for pin in ("ready_in", "valid_out", "record_out", "position")]
    comparator = "Capture.filter.compare."
    names = [*inputs, *outputs, "Capture.clk", "Capture.pending.buf.full",
             comparator+"hit", comparator+"limit", comparator+"sample"]
    requested = bindings(artifacts["netmap"], names)
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        simulate(work, artifacts["v"], rows, ivl)
        with (work/"wave.vcd").open() as lines:
            observed = list(samples(lines, requested, len(rows)))
    phases = 2 * len(rows) - 1
    require(len(observed) == phases, ("VCD phases", len(observed), phases))
    second = {}
    stream = iter(observed)
    for i, row in enumerate(rows, 1):
        pins = row["inputs"]
        value = pins["sample"]
        limit = (0, 32, 127, 255)[pins["profile"]]
        hit = int(value > limit if strict else value >= limit)
        for phase, key in (("before", "before"), ("after", "expect")):
            if i == 1 and key == "before":
                continue
            actual = next(stream)
            wanted = {"Capture."+pin: bit for pin, bit in (pins | row[key]).items()}
            wanted.update({"Capture.clk": int(phase == "after"),
                           "Capture.pending.buf.full": row[key]["valid_out"],
                           comparator+"hit": hit, comparator+"limit": limit, comparator+"sample": value})
            require(actual == wanted, (i, phase, actual, wanted))
            if i == 2:
                second[phase] = {k: v for k, v in actual.items() if k not in inputs and k != "Capture.clk"}
    return dict(samples=len(rows), phases=phases, sha256=sha256(encoded(observed)).hexdigest(),
                reset_hit=observed[0][comparator+"hit"], sample2=second)

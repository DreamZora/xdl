"""Reveal, exercise and independently replay the stage 92 reserved workload."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from . import oracle

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SEAL = "ced523a5fa832006bac7f181eaf7e9dab15e561c2202bd2c4c8f63bda04b33f5"
FROZEN = "9f303f4dceeea6708ce8f74a0f3ecb0e37155fffada9639334aeaa9d38876f74"
DRAFT = "98ba8a4adce0a1428233172dee7c89ba8199cb527deb4e7ff854abc6dd118b44"
CANDIDATE = HERE.parent / "candidate"
ARCHIVE = HERE / "results.json"
FORMATS = ("v", "sv", "rtlil", "gates")
INSTANCES = {"round": "scale", "mask": "patch", "delay": "align"}
INPUTS = (("rst", 1), ("step_en", 1), ("offer", 1), ("sample", 11), ("probe", 3),
          ("suspect", 1), ("prior", 13), ("allow", 13))


def check(condition, message):
    if not condition:
        raise ValueError(message)


def git_data(rev, path):
    return subprocess.check_output(["git", "show", f"{rev}:{path.relative_to(ROOT)}"], cwd=ROOT)


def verify_seal():
    for left, right in ((SEAL, FROZEN), (FROZEN, DRAFT)):
        subprocess.run(["git", "merge-base", "--is-ancestor", left, right], check=True, cwd=ROOT)
    seal = HERE / "seal.sha256"
    check(git_data(SEAL, seal) == seal.read_bytes(), "reserved tasks changed")
    vectors = oracle.trace()
    for line in seal.read_text().splitlines():
        digest, name = line.split()
        data = vectors.encode() if name == "vectors.jsonl" else (HERE / name).read_bytes()
        check(sha256(data).hexdigest() == digest, f"{name} has changed")
    candidate = CANDIDATE / "std"
    names = subprocess.check_output(["git", "ls-tree", "--name-only",
                                     f"{FROZEN}:{candidate.relative_to(ROOT)}"],
                                    text=True, cwd=ROOT).splitlines()
    check(sorted(x.name for x in candidate.iterdir()) == sorted(names), "candidate inventory")
    for path in candidate.iterdir():
        check(git_data(FROZEN, path) == path.read_bytes(), f"{path} has changed")
    for label in ("direct", "library"):
        path = HERE / label / "CalReceipt.xdl"
        check(git_data(DRAFT, path) == path.read_bytes(), f"{label} changed")
    expected = json.loads((HERE / "faults.json").read_text())
    check(expected == {f: oracle.first(f) for f in oracle.FAULTS}, "first differences changed")
    return vectors, expected


def circuits():
    direct = (HERE / "direct/CalReceipt.xdl").read_text()
    library = (HERE / "library/CalReceipt.xdl").read_text()
    yield "direct", direct, []
    yield "library", library, list(INSTANCES.values())
    # One change at a time identifies each replacement's independent cost.
    scale = library[library.index("        inst scale"):library.index("        inst patch")]
    yield "round", ("import std.numeric\n" + direct[:direct.index("        let whole")] +
                    scale + direct[direct.index("        let patched"):]), ["scale"]
    patch = library[library.index("        inst patch"):library.index("        inst align")]
    yield "mask", ("import std.bits as B\n" + direct[:direct.index("        let patched")] +
                   patch + direct[direct.index("        next first"):]), ["patch"]
    delay = library[library.index("        inst align"):]
    yield "delay", ("import std.queues\n" + direct[:direct.index("        reg first")] +
                    direct[direct.index("        let whole"):direct.index("        next first")] + delay), ["align"]
    # Attribute the area difference in this known-input workload. Keep both
    # variants separate from the two frozen drafts and the library itself.
    guard = direct.replace("((allow ^ 8191) & prior)", "(((allow ^ 8191) | record) & prior)")
    yield "equal_bits", guard, []
    delta = guard.replace("cat(patched != prior,", "cat(((prior ^ record) & allow) != 0,")
    yield "equal_bits_and_delta", delta, []


def invoke(work, *args, fail=False):
    proc = subprocess.run(args, cwd=work, text=True, capture_output=True, timeout=90)
    check((proc.returncode != 0) == fail, (args, proc.stderr[-1000:], proc.stdout[-400:]))
    return proc


def check_notices(stderr, names):
    check(len(stderr.splitlines()) == len(names), stderr)
    for name in names:
        check(any(": NOTICE N_UNVERIFIED_PARAMS:" in line and f"at CalReceipt.{name} " in line
                  for line in stderr.splitlines()), (name, stderr))


def simulate(work, command, names, rows, vector_file):
    job = invoke(work, *command, "--sim", vector_file)
    check_notices(job.stderr, names)
    output = job.stdout.splitlines()
    summary = json.loads(output.pop())
    total = len(rows)
    check(summary == dict(status="ok", engine="interpreter", samples=total, checked=total), summary)
    check(len(output) == total, "missing samples")
    for i, (observed, row) in enumerate(zip(output, rows), 1):
        check(json.loads(observed) == dict(sample=i, before=row.get("before"), after=row["expect"]),
              (i, observed, row))


def reject(work, command, source, expected):
    # Alter only the consumer. The frozen candidate files remain untouched.
    faults = {
        "half_up": ("scale.rounded))", """((slice(sample, 3, 0) == 8) & !bit_at(sample, 4))
            ? scale.rounded +% 1 : scale.rounded))"""),
        "mask_bit": ("mask = allow", "mask = allow ^ 1"),
        "short": ("N = 3", "N = 2"),
        "free_run": ("advance = step_en", "advance = step_en | !step_en"),
        "range": ("F = 4", "F = 11"),
    }
    path = work / "CalReceipt.xdl"
    check(set(faults) == set(expected) | {"range"}, faults)
    for name, (old, new) in faults.items():
        check(source.count(old) == 1, old)
        path.write_text(source.replace(old, new))
        proc = invoke(work, *command, "--sim", "vectors.jsonl", fail=True)
        if name == "range":
            check("E_CONSTRAINT: F < W failed (11 < 11)" in proc.stderr and
                  "CalReceipt.scale" in proc.stderr and not proc.stdout, proc.stderr)
            continue
        diff = expected[name]
        prefix = f"E_MISMATCH: sample {diff['sample']} phase={diff['phase']} signal="
        field = next(k for k in ("done", "report") if diff["wanted"][k] != diff["got"][k])
        prefix += f"{field} expected={diff['wanted'][field]} actual={diff['got'][field]}"
        check(prefix in proc.stderr and len(proc.stdout.splitlines()) == diff["sample"] - 1,
              (name, prefix, proc.stderr))
        # Compare all faulty pins as well as the first externally observable error.
        mutation = list(oracle.rows(name))
        (work / "bad.jsonl").write_text("".join(json.dumps(r) + "\n" for r in mutation))
        simulate(work, command, list(INSTANCES.values()), mutation, "bad.jsonl")
    path.write_text(source)


def bench(work, rows):
    def packed(row):
        value = 0
        for name, width in INPUTS:
            value = (value << width) | row["inputs"][name]
        for key in ("before", "expect"):
            pins = row.get(key, dict(done=0, report=0))
            value = (value << 15) | (pins["done"] << 14) | pins["report"]
        return f"{value:019x}\n"

    (work / "stim.hex").write_text("".join(map(packed, rows)))
    (work / "tb.v").write_text(f"""module tb;
reg clk, rst, step_en, offer, suspect;
reg [10:0] sample;
reg [2:0] probe;
reg [12:0] prior, allow;
reg [14:0] pre, post;
wire done;
wire [13:0] report;
reg [73:0] samples [0:{len(rows)-1}];
integer i;
CalReceipt dut(.clk(clk),.rst(rst),.step_en(step_en),.offer(offer),.sample(sample),
  .probe(probe),.suspect(suspect),.prior(prior),.allow(allow),.done(done),.report(report));
initial begin
  $readmemh("stim.hex", samples);
  clk=0;
  for(i=0;i<{len(rows)};i=i+1) begin
    {{rst,step_en,offer,sample,probe,suspect,prior,allow,pre,post}}=samples[i];
    #2;
    if(i>0 && {{done,report}}!==pre) begin $display("FAIL before %d",i+1); $finish; end
    clk=1; #2;
    if({{done,report}}!==post) begin $display("FAIL after %d",i+1); $finish; end
    clk=0; #2;
  end
  $display("PASS %d",i);
end
endmodule
""")


def replay(work, design, count):
    flag = "-g2012" if design.endswith(".sv") else "-g2005"
    invoke(work, "iverilog", flag, "-s", "tb", "-o", "sim", design, "tb.v")
    lines = invoke(work, "vvp", "sim").stdout.split()
    check(lines == ["PASS", str(count)], (design, lines[:20]))


def cone_digest(net):
    """Compare generic one-bit cells without internal names or allocation order.

    The three-stage chain is acyclic once reset and clock-enable are control
    pins on the flops. Keep all control pins and operators in the key.
    """
    names = {wire: f"{name}[{index}]" for name, port in net["ports"].items()
             if port["direction"] == "input" for index, wire in enumerate(port["bits"])}
    drivers = {}
    for cell in net["cells"].values():
        if cell["type"] == "$scopeinfo":
            continue
        outputs = [port for port, direction in cell["port_directions"].items() if direction == "output"]
        pin, = outputs
        wire, = cell["connections"][pin]
        check(wire not in drivers, "multiple drivers in structural check")
        drivers[wire] = cell

    def key(wire):
        if isinstance(wire, str):
            return wire
        if wire not in names:
            cell = drivers[wire]
            kind = cell["type"]
            inputs = [(pin, key(bits[0])) for pin, bits in sorted(cell["connections"].items())
                      if cell["port_directions"][pin] == "input"]
            if kind in ("$_AND_", "$_OR_", "$_XOR_"):
                inputs = sorted(value for _, value in inputs)
            names[wire] = sha256(json.dumps([kind, cell["parameters"], inputs],
                                            sort_keys=True).encode()).hexdigest()
        return names[wire]

    outputs = {name: [key(bit) for bit in port["bits"]] for name, port in net["ports"].items()
               if port["direction"] == "output"}
    all_cells = sorted(key(bit) for bit in drivers)
    return sha256(json.dumps([outputs, all_cells], sort_keys=True).encode()).hexdigest()


def measure(work, cmd, names, fmt, count):
    path = "design." + fmt
    job = invoke(work, *cmd, "--emit", fmt, "-o", path)
    check_notices(job.stderr, names)
    if fmt in ("v", "sv"):
        replay(work, path, count)
        read = ("read_verilog -sv " if fmt == "sv" else "read_verilog ") + path
    else:
        read = "read_rtlil " + path
        invoke(work, "yosys", "-qp", f"{read}; check -assert; write_verilog -noattr unpacked.v")
        replay(work, "unpacked.v", count)
    command = (f"{read}; synth -flatten -noabc -top CalReceipt; check -assert; "
               "write_verilog -noattr net.v; write_json net.json; ltp -noff; "
               "abc -lut 4; clean; check -assert; write_json lut.json; "
               "write_verilog -noattr lut.v; ltp -noff")
    log = invoke(work, "yosys", "-p", command).stdout
    depths = re.findall(r"Longest topological path in CalReceipt \(length=(\d+)\)", log)
    check(len(depths) == 2, depths)
    replay(work, "net.v", count)
    replay(work, "lut.v", count)

    def types(view):
        net = json.loads((work / f"{view}.json").read_text())["modules"]["CalReceipt"]
        return Counter(c["type"] for c in net["cells"].values() if c["type"] != "$scopeinfo")

    raw, mapped = types("net"), types("lut")
    ff = sum(n for cell, n in raw.items() if "DFF" in cell)
    check(ff == 45 and mapped["$lut"] + ff == sum(mapped.values()), (raw, mapped))
    net = json.loads((work / "net.json").read_text())["modules"]["CalReceipt"]
    return dict(generic=sum(raw.values()), ff_bits=ff, depth=int(depths[0]),
                lut4=mapped["$lut"], lut_depth=int(depths[1]), cones=cone_digest(net))


def run(compiler, library_root):
    vectors, expected = verify_seal()
    rows = [json.loads(line) for line in vectors.splitlines()]
    cases = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "vectors.jsonl").write_text(vectors)
        bench(work, rows)
        for name, source, names in circuits():
            path = work / "CalReceipt.xdl"
            path.write_text(source)
            command = [compiler, "CalReceipt.xdl"]
            if names:
                command.extend(["--library-root", library_root])
            simulate(work, command, names, rows, "vectors.jsonl")
            if name == "library":
                reject(work, command, source, expected)
                simulate(work, command, names, rows, "vectors.jsonl")
            result = {fmt: measure(work, command, names, fmt, len(rows)) for fmt in FORMATS}
            cases[name] = dict(notices=names, source=sha256(source.encode()).hexdigest(), hardware=result)
            print(name, {fmt: (r["generic"], r["depth"], r["lut4"], r["lut_depth"])
                         for fmt, r in result.items()}, flush=True)
        tools = dict(compiler=sha256(compiler.read_bytes()).hexdigest(),
                     yosys=invoke(work, "yosys", "-V").stdout.strip(),
                     iverilog=invoke(work, "iverilog", "-V").stdout.splitlines()[0])
    return dict(samples=len(rows), cases=cases, tools=tools, verified_faults=expected,
                range_diagnostic="E_CONSTRAINT")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--library-root", type=Path, default=CANDIDATE)
    parser.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    data = run(args.compiler.resolve(), args.library_root.resolve())
    if args.record:
        check(args.library_root.resolve() == CANDIDATE.resolve(), "archive only frozen candidate")
        save_report(args.record, json.dumps(data, indent=2, sort_keys=True) + "\n")
    else:
        archived = json.loads(ARCHIVE.read_text())
        for key in data:
            if key != "tools":
                check(data[key] == archived[key], f"{key} differs")
        if data["tools"] != archived["tools"]:
            print("tool identities changed", data["tools"])

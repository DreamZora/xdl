"""Run trusted Verilog models and compare every requested output bit."""
from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ..coverage import decode, require
from ..coverage.models import write_snapshot
from . import contract, inspect, prepare


def bench(plan):
    inputs, outputs = plan["inputs"], plan["outputs"]
    bits = sum(inputs.values())
    connections = []
    for direction, ports in (("stimulus", inputs), ("observed", outputs)):
        high = sum(ports.values())
        for port, width in ports.items():
            connections.append(f".\\{port} ({direction}[{high-1}:{high-width}])")
            high -= width
    return f"""\
`timescale 1ns/1ps
module xdl_replay_bench;
  reg [{bits-1}:0] stimulus;
  reg [{bits-1}:0] data [0:{plan['events']-1}];
  wire [{sum(outputs.values())-1}:0] observed;
  integer i;
  \\{plan['top']} dut ({', '.join(connections)});
  initial begin
    $readmemb("inputs.txt", data);
    for (i = 0; i < {plan['events']}; i = i+1) begin
      #10 stimulus = data[i];
      #10 $display("%0d %b", i+1, observed);
    end
    $finish(0);
  end
endmodule
"""


def run(work, *args, stdout=None):
    proc = subprocess.run(args, cwd=work, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          stdout=stdout or subprocess.DEVNULL, timeout=180)
    error = proc.stderr.decode(errors="replace").strip()
    require(proc.returncode == 0, f"{args[0]} exit {proc.returncode}: {error[-1024:]}")
    require(not re.search(r"Resizing cell port|expects \d+ bits?|dangling input port|"
                          r"parameter .* not found|coerced to|[Pp]runing \d+ high bits", error),
            f"port mismatch: {error[-1024:]}")


def simulate(work, plan, model_root):
    require(("model" in plan) == (model_root is not None), "specify --model-root exactly for model contracts")
    sources = []
    if model_root is not None:
        model = plan["model"]
        files = {name: (Path(model_root)/name).read_bytes() for name in model["files"]}
        for name, content in files.items():
            require(sha256(content).hexdigest() == model["files"][name], f"model mismatch: {name}")
        write_snapshot(work, files)
        run(work, "iverilog", "-g2005", "-E", "-o", "models.v",
            *["-D"+s for s in model["defines"]], "-I", "pinned",
            *["pinned/"+name for name in model["sources"]])
        sources.append("models.v")
    # Do not optimize before checking. An undriven intermediate wire can
    # disappear during optimization and leave a legal constant output.
    top = plan["top"]
    run(work, "yosys", "-qp", f"read_json net.json; check -assert {top}; write_verilog -noattr dut.v")
    sources.append("dut.v")
    run(work, "yosys", "-qp", "read_verilog -defer " + " ".join(sources)
        + f"; hierarchy -simcheck -top {top}; proc; check -assert {top}")
    (work/"bench.v").write_text(bench(plan))
    run(work, "iverilog", "-g2005", "-s", "xdl_replay_bench", "-o", "sim", *sources, "bench.v")
    with (work/"trace").open("wb") as stream:
        run(work, "vvp", "sim", stdout=stream)


def compare(plan, trace, oracle):
    width = sum(plan["outputs"].values())
    first = None
    mismatches = count = 0
    for count, line in enumerate(trace, 1):
        index, _, sample = line.rstrip("\n").partition(" ")
        require(index == str(count) and len(sample) == width and re.fullmatch("[01xz]+", sample),
                f"bad simulator output at event {count}: {line[:120]}")
        if count <= plan["warmup"]:
            continue
        expected = oracle.readline().rstrip("\n")
        require(len(expected) == width, f"missing reference at event {count}")
        if sample == expected:
            continue
        mismatches += 1
        if first is None:
            pos = 0
            for port, bits in plan["outputs"].items():
                want, got = expected[pos:pos+bits], sample[pos:pos+bits]
                if want != got:
                    first = dict(event=count, port=port, expected=want, actual=got)
                    break
                pos += bits
    require(count == plan["events"] and not oracle.readline(), f"incomplete trace: {count} events")
    return dict(events=count, checked=count-plan["warmup"], first=first, mismatches=mismatches,
                functional_replay="failed" if first else "passed")


def replay(*, contract_path, netlist, vectors, model_root=None, receipt=None):
    raw, net = contract_path.read_bytes(), netlist.read_bytes()
    plan = contract(raw)
    pins = inspect(plan, net)
    vector_hash = sha256()

    def events():
        with vectors.open("rb") as rows:
            for row in rows:
                vector_hash.update(row)
                yield row

    with TemporaryDirectory(prefix="xdl-replay-") as tmp:
        work = Path(tmp)
        with (work/"inputs.txt").open("w") as inputs, (work/"oracle").open("w") as oracle:
            prepare(plan, events(), inputs, oracle)
        hashes = dict(contract=sha256(raw).hexdigest(), netlist=sha256(net).hexdigest(),
                      vectors=vector_hash.hexdigest())
        if receipt is not None:
            require(decode(receipt.read_bytes()) == hashes, "receipt does not match artifacts")
        (work/"net.json").write_bytes(net)
        simulate(work, plan, model_root)
        with (work/"trace").open() as trace, (work/"oracle").open() as oracle:
            result = compare(plan, trace, oracle)
    ok = result["first"] is None and not pins["mismatches"]
    return dict(format="xdl-replay-v1", top=plan["top"], status="passed" if ok else "failed",
                inputs=hashes, binding="checked" if receipt is not None else "unchecked",
                model=plan.get("model"), cells=plan["cells"], pins=pins, timing="not_run",
                warmup=plan["warmup"], outputs=plan["outputs"],
                tools={tool: sha256(Path(shutil.which(tool)).read_bytes()).hexdigest()
                       for tool in ("yosys", "iverilog", "vvp")}, **result)

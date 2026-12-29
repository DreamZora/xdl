"""Check each of the four exports before and after generic synthesis."""
import json

from experiments.stage7a.runner import check_ports
from experiments.stage13.hardware import logic
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, simulate


def hardware(work, top, order, art, inputs, outputs, rows, fault=None):
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs)) + "\n" for r in rows))
    checks = [(n, phase, pack(row[field], outputs)) for n, row in enumerate(rows, 1)
              for phase, field in (("before", "before"), ("after", "expect")) if field in row]
    result = {}
    for fmt, read in FORMATS.items():
        source = top + "." + fmt
        (work / source).write_text(art[fmt])
        call(work, "yosys", "-qp", f"{read} {source}; hierarchy -check -top {top}; "
             "proc; check -assert; write_json raw.json; write_verilog -noattr raw.v; "
             "synth -flatten -noabc; scc -expect 0; check -assert; write_json net.json; "
             "write_verilog -noattr net.v")
        for step in ("raw", "net"):
            design = json.loads((work / (step + ".json")).read_text())["modules"][top]
            check_ports(design, inputs, outputs)
            if step == "raw":
                require(list(design["ports"]) == order, (fmt, list(design["ports"])))
            else:
                pins = design["ports"]
                ready = [key for key in order if key.endswith("_ready")]
                pins.update(ready_out=pins[ready[-1]], ready_in=pins[ready[0]])
                result[fmt] = logic(design)
            dut = source if step == "raw" and fmt in ("sv", "v") else step + ".v"
            observed = simulate(work, dut, top)
            first = None
            for line, (n, phase, want) in zip(observed, checks, strict=True):
                got = line.split()
                require(len(got) == len(outputs), line)
                if first is None and got != want:
                    key, a, b = next((k, a, b) for k, a, b in zip(outputs, want, got) if a != b)
                    first = (n, phase, key, int(a, 2), int(b, 2))
            require(first == fault, (fmt, step, first, fault))
    return result

"""Check outputs and observe physical flop enables, D and Q after Yosys synthesis."""
import json
import subprocess

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, require, word
from experiments.stage91.widths.cost import FORMATS
from experiments.syntax.verify_rtl import check_language

INPUTS = {
    "meters": dict(ca=1, cb=1, clear_a=1, clear_b=1, run_a=1, run_b=1, delta_a=5, delta_b=9),
    "pages": dict(clk=1, rst=1, replace=1, fetch=1, src=3, dst=3, marks=13, value=13),
}


def probes(top, fmt):
    flops = {c["connections"]["Q"][0]: c for c in top["cells"].values()
             if "DFF" in c["type"]}
    pins = {"Q": [], "D": [], "E": []}
    for address in range(5):
        name = f"xumi$cache${address}" if fmt == "gates" else f"cache[{address}]"
        bits = top["netnames"][name]["bits"]
        require(len(bits) == 13, (fmt, name))
        for bit in bits:
            cell = flops[bit]
            wires = cell["connections"]
            require(cell["type"] == "$_DFFE_PP_" and wires["C"] == top["ports"]["clk"]["bits"],
                    (fmt, name, bit, cell))
            for pin in pins:
                pins[pin].extend(wires[pin])
    require(len(set(pins["Q"])) == 65, (fmt, pins["Q"]))
    for pin, bits in pins.items():
        top["ports"][pin] = dict(direction="output", bits=bits)
    return {pin: len(bits) for pin, bits in pins.items()}


def writes(work, exe, rows, captured, counts):
    edges, accepted, observed, repeated = [], [], [], []
    state = [0x1023, 0xABC, 0x1FFE, 1, 0x1952]
    for i, (row, sample) in enumerate(zip(rows, captured, strict=True), 1):
        x = row["inputs"]
        if x["clk"]:
            edges.append(i)
            address = x["dst"]
            if not x["rst"] and x["replace"] and address < 5:
                mask = x["marks"]
                accepted.append([i, address, x["value"], mask])
                new = (state[address] & ~mask) | (x["value"] & mask)
                if new == state[address] and mask:
                    repeated.append(i)
                state[address] = new
            # Use the previous low sample of the actual mapped input pins.
            for slot in range(5):
                mask = (int(low["E"], 2) >> (13 * slot)) & 8191
                if mask:
                    data = (int(low["D"], 2) >> (13 * slot)) & 8191
                    observed.append([i, slot, data, mask])
        else:
            low = sample
        require(sample["Q"] == "".join(word(v, 13) for v in reversed(state)),
                (i, sample["Q"], state))
    contract = dict(edges=edges, latency=0, depth=5, width=13, accepted=accepted,
                    observed=observed, sampled_edges=edges)
    path = work / "writes.json"
    path.write_text(json.dumps(contract))
    report = json.loads(call(work, exe, "replay", "writes", path))
    require(report["status"] == "matched" and report["observed_bits"] == counts["bits"]
            and report["observed"] == counts["writes"] and report["zero_masks"] == counts["zero_mask"],
            report)
    # Losing an idempotent write cannot be detected by observing Q alone.
    require(repeated[0] == 26 and len(repeated) == 141, repeated)
    contract["observed"] = [v for v in observed if v[0] != repeated[0]]
    path.write_text(json.dumps(contract))
    bad = subprocess.run([exe, "replay", "writes", path], cwd=work, timeout=30,
                         text=True, capture_output=True)
    reason = json.loads(bad.stdout)
    require(bad.returncode == 1 and reason["differences"] == 1
            and reason["first"]["kind"] == "missing" and reason["first"]["event"] == 26
            and reason["first"]["missing"] == 4096, reason)


def settle(rows):
    """Present inputs at stable clock levels before each meter transition."""
    previous = None
    for row in rows:
        if previous:
            pins = previous["inputs"]
            yield dict(inputs=dict(row["inputs"], ca=pins["ca"], cb=pins["cb"]),
                       expect=previous["expect"])
        yield row
        previous = row


def hardware(work, cmd, top, outputs, rows, counts):
    inputs = INPUTS[top]
    if top == "meters":
        rows = list(settle(rows))
    (work / "rows.txt").write_text("".join(
        "".join(word(r["inputs"][p], w) for p, w in inputs.items()) + "\n" for r in rows))
    for fmt, read in FORMATS.items():
        dut = "dut." + fmt
        (work / dut).write_text(call(work, *cmd, "--emit", fmt))
        if fmt in ("sv", "v"):
            check_language(work, fmt)
        call(work, "yosys", "-qp", f"{read} {dut}; hierarchy -check -top {top}; proc; "
             "check -assert; write_verilog -noattr raw.v; synth -flatten -noabc; "
             "check -assert; scc -expect 0; write_json mapped.json")
        if fmt not in ("sv", "v"):
            dut = "raw.v"
            check_language(work, "v", "raw")
        design = json.loads((work / "mapped.json").read_text())
        module = design["modules"][top]
        check_ports(module, inputs, outputs)
        cost = logic(module)
        extra = probes(module, fmt) if top == "pages" else {}
        (work / "probes.json").write_text(json.dumps(design))
        # Normalize aliases so the original init attributes follow Q, not a wire.
        call(work, "yosys", "-qp", "read_json probes.json; opt_clean; check -assert; write_verilog -noattr mapped.v")
        check_language(work, "v", "mapped")
        for source in (dut, "mapped.v"):
            pins = outputs if source == dut else outputs | extra
            (work / "bench.v").write_text(bench(inputs, pins, top, len(rows)))
            call(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", source, "bench.v")
            trace = [dict(zip(pins, line.split(), strict=True))
                     for line in call(work, "vvp", "sim").splitlines()]
            for i, (row, sample) in enumerate(zip(rows, trace, strict=True), 1):
                for pin, value in row["expect"].items():
                    width = outputs[pin]
                    want = "x" * width if value is None else word(value, width)
                    require(sample[pin] == want, (fmt, source, i, pin, sample[pin], want))
            if extra and source == "mapped.v":
                writes(work, cmd[0], rows, trace, counts)
        print(fmt, cost)

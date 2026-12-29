"""Probe external pins on both phases and internal state on the original dual RTL."""
import json

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, require
from experiments.stage91.widths.cost import FORMATS

from . import expected, vectors


def bits(value, width):
    return f"{value:0{width}b}"


def stimulus(work, n, w):
    inputs = dict(clk=1, rst=1, src_valid=1, src_data=w, dst_ready=1)
    outputs = dict(src_ready=1, dst_valid=1, dst_data=w, mirror_data=w+1)
    rows, wanted = [], []
    for row, result in zip(vectors(w), expected(n, w)):
        for clk, phase in enumerate(["before", "after"]):
            pins = dict(clk=clk, **row)
            rows.append("".join(bits(pins[key], width) for key, width in inputs.items()))
            values = result[phase]
            if values is None:
                # First observation is pre-reset. Only the ready path is combinational.
                wanted.append([str(pins["dst_ready"]), "x", "x"*w, "x"*(w+1)])
            else:
                wanted.append([bits(values[key], width) for key, width in outputs.items()])
    (work / "rows.txt").write_text("\n".join(rows) + "\n")
    (work / "bench.v").write_text(bench(inputs, outputs, "Top", len(rows)))
    return inputs, outputs, wanted


def replay(work, source, wanted, state_path=None):
    bench_path = "bench.v"
    if state_path:
        text = (work / bench_path).read_text()
        bench_path = "probe.v"
        display = f'$display("state %b", dut.{state_path});'
        (work / bench_path).write_text(text.replace("mirror_data);\n    end",
                                                    f"mirror_data); {display}\n    end"))
    mode = "-g2012" if source.endswith(".sv") else "-g2005"
    call(work, "iverilog", mode, "-s", "bench", "-o", "sim", source, bench_path)
    rows = call(work, "vvp", "sim").splitlines()
    observed = rows[::2] if state_path else rows
    require([r.split() for r in observed] == wanted, (source, observed[:5], wanted[:5]))
    return [r.removeprefix("state ") for r in rows[1::2]] if state_path else None


def hardware(work, cmd, n, w, state_path, *, reordered=False):
    inputs, outputs, wanted = stimulus(work, n, w)
    costs, snapshots = {}, []
    for fmt, reader in FORMATS.items():
        dut = f"dut.{fmt}"
        (work / dut).write_text(call(work, *cmd, "--emit", fmt))
        call(work, "yosys", "-qp",
             f"{reader} {dut}; hierarchy -check -top Top; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
             "scc -expect 0; write_json cells.json; write_verilog -noattr mapped.v")
        top = json.loads((work / "cells.json").read_text())["modules"]["Top"]
        check_ports(top, inputs, outputs)
        costs[fmt] = logic(top)
        # Check the actual flattened wires, not just the total DFF count.
        first = top["netnames"][state_path]["bits"]
        mirror = top["ports"]["mirror_data"]["bits"]
        encoded = first[1:] + first[:1] if reordered else first
        require(mirror == encoded and all(isinstance(bit, int) for bit in first),
                (state_path, fmt, first, mirror))
        if fmt in ("sv", "v"):
            snapshots.append(replay(work, dut, wanted, state_path))
        else:
            replay(work, "raw.v", wanted)
        replay(work, "mapped.v", wanted)

    # A first-stage snapshot must contain the latest accepted word, including
    # invalid payloads. The packed representation is allowed to change.
    saved, expected_state = "x" * (w+1), []
    for row in vectors(w):
        expected_state.append(saved)
        if row["rst"]:
            saved = "0" * (w+1)
        elif row["dst_ready"]:
            valid = str(row["src_valid"])
            payload = bits(row["src_data"], w)
            saved = payload + valid if reordered else valid + payload
        expected_state.append(saved)
    require(snapshots == [expected_state] * 2, (state_path, snapshots, expected_state))
    require(all(c == costs["v"] for c in costs.values()), costs)
    return dict(cost=costs["v"], second_word=snapshots[0][3])

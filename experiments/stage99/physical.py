"""Read the actual binding report and replay both emitted RTL dialects."""
import json

from xumi_tools.coverage import require


def bench(top, signature, rows):
    """Use only public ports; compare all pins before and after each rising edge."""
    text = ["module tb;"]
    ports = signature["inputs"] | signature["outputs"]
    for name, port in ports.items():
        kind = "reg" if name in signature["inputs"] else "wire"
        text.append(f"{kind} [{port['width'] - 1}:0] {name};")
    args = ", ".join(f".{name}({name})" for name in ports)
    text += [f"{top} dut({args});", "initial begin", "clk = 0;"]
    names = list(signature["outputs"])
    fields = " ".join(["%0d"] * len(names))
    sample = f'$display("{fields}", {", ".join(names)});'
    for row in rows:
        for name, value in row["inputs"].items():
            text.append(f"{name} = {value};")
        text.append("#1;")
        if "before" in row:
            text.append(sample)
        text += ["clk = 1; #1;", sample, "clk = 0; #1;"]
    return "\n".join(text + ["end", "endmodule"]) + "\n"


def physical(root, run, top, cell, rows):
    out = root / "out"
    report = json.loads((out / "panel.binding").read_text())
    gate = report["instances"][f"{top}.gate"]
    definition = report["definitions"][gate["definition"]]
    label = f"alarm_v{cell}"
    require(definition["cell"] == label and definition["pins"] ==
            {"A": "primary", "B": "secondary", "Y": "fault"}, definition)
    require(report["physical_verification"] == "not_run", report)
    sources = {"ledger": ["crc_bad", "length_bad"], "calibrator": ["too_hot", "low_supply"]}
    for key, source in zip(("primary", "secondary"), sources[top], strict=True):
        require(gate["connections"][key]["references"] == [source], gate)
    signature = json.loads((out / "signature").read_text())
    (out / "tb.v").write_text(bench(top, signature, rows))
    expected = [row[phase] for row in rows for phase in ("before", "expect") if phase in row]
    model = f"cells/{cell}/{label}.v"
    for fmt, mode in (("v", "-g2005"), ("sv", "-g2012")):
        design = f"out/panel.{fmt}"
        lines = (root / design).read_text().splitlines()
        line = definition["rtl_line" if fmt == "v" else "sv_line"]
        require(f"{label} physical(" in lines[line-1], label)
        for pins in ("connections", "bound_connections"):
            for name, port in gate[pins].items():
                span = port[fmt]
                token = lines[span["line"]-1][span["column"]-1:span["end_column"]-1]
                require(token == name, (name, token))
        run("iverilog", mode, "-tnull", design, model)
        run("iverilog", mode, "-s", "tb", "-o", "out/sim", design, model, "out/tb.v")
        trace = run("vvp", "out/sim").splitlines()
        for i, (line, pins) in enumerate(zip(trace, expected, strict=True)):
            state = dict(zip(signature["outputs"], map(int, line.split()), strict=True))
            require(state == pins, (top, cell, fmt, i, state, pins))
    return dict(cell=label, phases_per_format=len(expected), pins=sources[top])

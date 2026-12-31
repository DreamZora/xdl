"""Compare explicit registered and bypass+fabric DSP implementations at equal latency."""
import json

from xumi_tools.coverage import require
from ..stage53db.__main__ import FLAGS, dsp_cell, modify
from ..syntax.verify_rtl import run


def external(net, stages):
    """Delay the 16 routed result bits without resetting in-flight products."""
    top = net["modules"]["Product"]
    cell = dsp_cell(top)
    pins = cell["connections"]
    require(stages in (2, 3) and set(pins) == {"A", "B", "O"}, "expected bypass DSP")
    wires = [bit for entry in top["netnames"].values() for bit in entry["bits"] if type(bit) is int]
    fresh = max(wires) + 1
    capture = pins["O"][:16]
    for stage in range(stages):
        name = f"delay{stages - stage}"
        signals = list(range(fresh, fresh + 16))
        fresh += 16
        top["netnames"][name] = dict(hide_name=0, bits=signals, attributes={})
        for i, (d, q) in enumerate(zip(signals, capture, strict=True)):
            top["cells"][f"{name}_bit{i}"] = dict(
                type="SB_DFF", hide_name=0, parameters={}, attributes={},
                port_directions=dict(C="input", D="input", Q="output"),
                connections=dict(C=top["ports"]["clk"]["bits"], D=[d], Q=[q]))
        capture = signals
    pins["O"][:16] = capture
    return net


def route(work, patched, template, config, bypass, stages):
    for name, net in (("internal", modify(template, config)),
                      ("external", external(modify(template, bypass), stages))):
        dst = work / name
        dst.mkdir(parents=True)
        (dst / "net.json").write_text(json.dumps(net))
        log = run(dst, patched, *FLAGS, "--json", "net.json", timeout=90)
        require(("UP5K DSP boundary timing only" in log) == (name == "internal"),
                "unexpected timing scope")
        (dst / "route.log").write_text(log)

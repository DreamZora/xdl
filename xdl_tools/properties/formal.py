"""Check pin assertions, response or history on a separate hardware copy."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..verify.formal import READ, model, proved, run, validate_flat
from . import AssertPin, Past, Response, Stable, replay


def monitor(top, rule):
    """Attach a port-only checker to the emitted design, never to the actual build."""
    wires = [f"input [{width-1}:0] {key}" for key, width in top.inputs.items()]
    wires.extend(["output xdl_hit", "output xdl_checked", "output xdl_failed"])
    lines = [f"module XdlCheck({', '.join(wires)});"]
    for name, width in top.outputs.items():
        lines.append(f"wire [{width-1}:0] {name};")
    connections = ", ".join(f".{k}({k})" for k in top.inputs | top.outputs)
    lines.append(f"{top.name} xdl_dut({connections});")
    head = "\n".join(lines)
    if isinstance(rule, (AssertPin, Past, Stable)):
        return head + history_monitor(top, rule)
    enabled = f"!{rule.reset}"
    if rule.enable:
        enabled += f" && {rule.enable}"
    trigger = " && ".join(rule.trigger)
    last = rule.within - 1
    return head + f"""
    wire xdl_enabled = {enabled};
    reg [{last}:0] xdl_age;
    assign xdl_hit = xdl_enabled && {trigger};
    assign xdl_checked = xdl_enabled && (|xdl_age) && ({rule.response} || xdl_age[{last}]);
    assign xdl_failed = xdl_enabled && xdl_age[{last}] && !{rule.response};
    always @(posedge {top.clock})
        if (!xdl_enabled) xdl_age <= 0;
        else xdl_age <= ({rule.response} ? 0 : (xdl_age << 1)) | xdl_hit;
endmodule
"""


def history_monitor(top, rule):
    """Compare on the selected edge or shift sample and validity in parallel."""
    enabled = f"!{rule.reset}"
    if rule.cancel:
        enabled += f" && !{rule.cancel}"
    if isinstance(rule, Stable):
        trigger = f"{rule.valid} && !{rule.ready}"
    else:
        trigger = " && ".join(rule.trigger) or "1'b1"
    data = top.data | top.outputs
    if isinstance(rule, AssertPin):
        width = data[rule.signal]
        return f"""
    assign xdl_hit = {enabled} && {trigger};
    assign xdl_checked = xdl_hit;
    assign xdl_failed = xdl_hit && ({rule.signal} != {width}'d{rule.equals});
endmodule
"""
    width = sum(data[key] for key in rule.sources)
    source = ", ".join(rule.sources)
    target = ", ".join(rule.targets)
    size = width * rule.cycles
    return f"""
    wire xdl_enabled = {enabled};
    reg [{rule.cycles - 1}:0] xdl_due;
    reg [{size - 1}:0] xdl_history;
    assign xdl_hit = xdl_enabled && {trigger};
    assign xdl_checked = xdl_enabled && xdl_due[{rule.cycles - 1}];
    assign xdl_failed = xdl_checked && (xdl_history[{size - 1}:{size - width}] != {{{target}}});
    always @(posedge {top.clock}) begin
        if (!xdl_enabled) xdl_due <= 0;
        else xdl_due <= (xdl_due << 1) | xdl_hit;
        xdl_history <= (xdl_history << {width}) | {{{source}}};
    end
endmodule
"""


def check(command, rule, *, target="sv", depth=8, yosys="yosys"):
    """Find a reachable witness or separately try proving the universal window."""
    if target not in READ or type(depth) is not int or depth < 2:
        raise ValueError("expected a hardware target and depth >= 2")
    if isinstance(rule, AssertPin):
        history = 0
    elif isinstance(rule, Response):
        history = rule.within
    elif isinstance(rule, (Past, Stable)):
        history = rule.cycles
    else:
        raise ValueError("formal checks require AssertPin, Response, Past or Stable")
    top = rule.bind(command)
    report = dict(module=top.name, target=target, depth=depth, phase="before")
    options = ["--no-source-comments"] if target in ("sv", "v") else []
    dut = run([*command, "--emit", target, *options])
    with TemporaryDirectory(prefix="xdl-property-") as folder:
        work = Path(folder)
        (work / "dut").write_text(dut)
        (work / "monitor.v").write_text(monitor(top, rule))
        script = [f"{READ[target]} dut", "read_verilog monitor.v",
                  "hierarchy -check -top XdlCheck", "proc", "check -assert",
                  "flatten", "opt_clean", "write_json flat.json"]
        for pin in ("hit", "checked", "failed"):
            script.append(f"tee -o {pin} sat -seq {depth} -set-at 1 {top.reset} 1 "
                          f"-prove-skip 1 -prove xdl_{pin} 0 -show-ports -timeout 10")
        # N transitions flush every bit of arbitrary monitor history. A failure
        # after that point in *any* state refutes this stronger local claim, but
        # need not be reachable after reset, so never replay it as a DUT failure.
        script.append(f"tee -o window sat -seq {history + 1} -prove-skip {history} "
                      "-prove xdl_failed 0 -timeout 10")
        (work / "verify.ys").write_text("\n".join(script) + "\n")
        run([yosys, "-Q", "-T", "-s", "verify.ys"], cwd=work, timeout=60)
        validate_flat(top, json.loads((work / "flat.json").read_text()))
        hit, checked, failed = (
            model((work / pin).read_text(), top, depth, "xdl_" + pin)
            for pin in ("hit", "checked", "failed")
        )
        universal = proved((work / "window").read_text())
    report.update(trigger_reached=bool(hit), obligation_checked=bool(checked))
    if failed:
        if not hit or not checked or universal:
            raise RuntimeError("counterexample contradicts coverage or proof")
        result = replay(command, rule, failed)
        if not result["first"] or result["first"]["sample"] != len(failed):
            raise RuntimeError("solver and interpreter disagree about first failure")
        return dict(report, status="counterexample", inputs=failed, replay=result)
    if not hit:
        status = "not_triggered"
    elif not checked:
        status = "unobserved"
    else:
        status = "proved" if universal else "bounded"
    return dict(report, status=status)

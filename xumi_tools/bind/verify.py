"""Explicit, bounded digital-model checks using Icarus on trusted inputs only."""
from pathlib import Path
import re
import subprocess
import tempfile

from .schema import lanes, require

MAX_BITS = 16
BENCH = "XumiBindBench"


def packed(terms):
    return "{" + ", ".join(terms) + "}"


def clocked(binding, stimuli, bits, checks):
    """Exercise a complete old state and one transition, then observe every new stage."""
    b = binding["behavior"]
    clk, rst = (stimuli[b[k]] for k in ("clock", "reset"))
    en = stimuli.get(b.get("enable"))
    active, reset = int(b["edge"] == "rising"), int(b["polarity"] == "high")
    outputs, paths = binding["outputs"], lanes(b)
    width, depth, state = sum(outputs.values()), binding["latency"], binding["state_bits"]
    data = packed(stimuli[paths[k]["data"]] for k in outputs)
    initial = packed(f"{w}'d{paths[k]['reset_value']}" for k, w in outputs.items())
    apply = packed([rst] + ([en] if en else []) + [data])
    advance = f"{rst} = {1-reset}; " + (f"{en} = 1;" if en else "")
    observed = packed(f"gold{n}" for n in range(len(outputs)))
    # The oldest stage lives at the MSB. Cross-check the compiler's own RTL
    # against this packed queue as well as comparing with the physical model.
    # Change controls while the clock is held active to expose transparent
    # latches and asynchronous controls that can mimic edge-triggered behavior.
    tasks = f"""
integer j;
reg [{state-1}:0] history;
task sample;
begin
    if ({observed} !== history[{state-1}:{state-width}])
        $fatal(1,"case=%d time=%t Xumi history=%b output=%b",i,$time,history,{observed});
    {checks}
end
endtask
task pulse(input known);
begin
    #1; if (known) sample;
    if ({rst} == {reset}) history = {{{depth}{{{initial}}}}};
    else if ({en or "1'b1"}) history = (history << {width}) | {data};
    {clk} = {active}; #1; sample;
    {apply} = ~{apply}; #1; sample;
    {clk} = {1-active}; #1; sample;
end
endtask"""
    # The high bits supply all old states, oldest word first. The low bits
    # select reset, optional enable and the new word. Drain even on hold/reset:
    # observing only the first output would miss changes to internal stages.
    step = f"""
{clk} = {1-active}; {rst} = {reset}; {data} = 0; {f'{en} = 1;' if en else ''}
pulse(0);
for (j=0; j<{depth}; j=j+1) begin
    {advance} {data} = i >> ({bits} - (j+1)*{width});
    pulse(1);
end
if (history !== i[{bits-1}:{bits-state}]) $fatal(1,"failed to load case %d",i);
{apply} = i; pulse(1);
for (j=1; j<{depth}; j=j+1) begin
    {advance} {data} = 0; pulse(1);
end"""
    return tasks, step


def testbench(binding, names, original, replacement, module):
    b, inputs, outputs = binding["behavior"], binding["inputs"], binding["outputs"]
    bits = sum(inputs.values()) + binding["state_bits"] - int("clock" in b)
    require(bits <= MAX_BITS, f"exhaustive verification requires <= {MAX_BITS} bits, got {bits}", "E_SIM")
    cases = 1 << bits
    code = [original, replacement.replace(f"module {module}(", "module XumiBindActual(", 1),
            f"module {BENCH};", "integer i;"]
    stimuli = {k: f"s{n}" for n, k in enumerate(inputs)}
    for k, width in inputs.items():
        code.append(f"reg [{width-1}:0] {stimuli[k]};")
    for tag, mod in (("gold", module), ("cell", "XumiBindActual")):
        drives = {k: f"{tag}{n}" for n, k in enumerate(outputs)}
        for k, width in outputs.items():
            code.append(f"wire [{width-1}:0] {drives[k]};")
        ports = ", ".join(f".{names[k]}({var})" for k, var in (stimuli | drives).items())
        code.append(f"{mod} {tag}_dut({ports});")
    checks = []
    for n, k in enumerate(outputs):
        checks.append(f'if ((^gold{n} === 1\'bx) || gold{n} !== cell{n}) '
                      f'$fatal(1,"case=%d time=%t {k} expected=%b actual=%b",i,$time,gold{n},cell{n});')
    if b["kind"] == "combinational":
        step = (f"{packed(stimuli.values())} = i;\n" if stimuli else "") + "#1;\n" + "\n".join(checks)
    else:
        tasks, step = clocked(binding, stimuli, bits, "\n".join(checks))
        code.append(tasks)
    code.append(f"""initial begin
for (i=0; i<{cases}; i=i+1) begin
{step}
end
$display("XUMI_BIND_OK %0d",i);
$finish;
end
endmodule""")
    return "\n".join(code) + "\n", cases


def execute(command, directory):
    try:
        result = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"E_SIM: {exc}") from exc
    require(result.returncode == 0, f"{command[0]}: {result.stderr}{result.stdout}", "E_SIM")
    return result


def compile_model(text, models, top, folder):
    (folder / "design.v").write_text(text, encoding="utf8")
    result = execute(["iverilog", "-g2012", "-Wall", "-s", top, "-o", "sim", "design.v", *models], folder)
    for line in result.stderr.splitlines():
        if re.search(r"expects \d+ bits?|dangling input port|parameter .* not found|coerced to", line, re.I):
            raise ValueError(f"E_PIN: {line}")


def verify(binding, names, original, replacement, module, model):
    text, cases = testbench(binding, names, original, replacement, module)
    with tempfile.TemporaryDirectory(prefix="xumi-leaf-") as tmp:
        compile_model(text, [model], BENCH, Path(tmp))
        run = execute(["vvp", "sim"], tmp)
        require(f"XUMI_BIND_OK {cases}" in run.stdout.splitlines(), "missing completion marker", "E_SIM")
    return {"status": "passed", "cases": cases}


def elaborate(text, models, top):
    """Also check all selected model files together under the actual root."""
    with tempfile.TemporaryDirectory(prefix="xumi-bound-") as tmp:
        compile_model(text, sorted(set(models)), top, Path(tmp))

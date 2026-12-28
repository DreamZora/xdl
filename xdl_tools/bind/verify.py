"""Explicit, bounded digital-model checks using Icarus on trusted inputs only."""
from pathlib import Path
import re
import subprocess
import tempfile

from .schema import require

MAX_BITS = 16
BENCH = "XdlBindBench"


def packed(terms):
    return "{" + ", ".join(terms) + "}"


def testbench(binding, names, original, replacement, module):
    b, inputs, outputs = binding["behavior"], binding["inputs"], binding["outputs"]
    bits = sum(inputs.values()) + binding["state_bits"] - int("clock" in b)
    require(bits <= MAX_BITS, f"exhaustive verification requires <= {MAX_BITS} bits, got {bits}", "E_SIM")
    cases = 1 << bits
    code = [original, replacement.replace(f"module {module}(", "module XdlBindActual(", 1),
            f"module {BENCH};", "integer i;"]
    stimuli = {k: f"s{n}" for n, k in enumerate(inputs)}
    for k, width in inputs.items():
        code.append(f"reg [{width-1}:0] {stimuli[k]};")
    for tag, mod in (("gold", module), ("cell", "XdlBindActual")):
        drives = {k: f"{tag}{n}" for n, k in enumerate(outputs)}
        for k, width in outputs.items():
            code.append(f"wire [{width-1}:0] {drives[k]};")
        ports = ", ".join(f".{names[k]}({var})" for k, var in (stimuli | drives).items())
        code.append(f"{mod} {tag}_dut({ports});")
    checks = []
    for n, k in enumerate(outputs):
        checks.append(f'if ((^gold{n} === 1\'bx) || gold{n} !== cell{n}) '
                      f'$fatal(1,"case=%d time=%t {k} expected=%b actual=%b",i,$time,gold{n},cell{n});')
    compare = "#1;\n" + "\n".join(checks)
    if b["kind"] == "combinational":
        step = (f"{packed(stimuli.values())} = i;\n" if stimuli else "") + compare
    else:
        clk, rst, data = (stimuli[b[k]] for k in ("clock", "reset", "data"))
        en = stimuli.get(b.get("enable"))
        active, reset = int(b["edge"] == "rising"), int(b["polarity"] == "high")
        old = f"i >> {bits-binding['state_bits']}"
        apply = packed([rst] + ([en] if en else []) + [data])
        # Each vector first establishes a known starting state, even for a cell
        # that incorrectly masks reset while disabled. Sample both sides of
        # the active edge and the return edge after changing the controls.
        edge = f"{clk} = {active}; {compare}\n{clk} = {1-active}; {compare}"
        step = f"""
{clk} = {1-active}; {rst} = {reset}; {data} = 0; {f'{en} = 1;' if en else ''}
#1; {edge}
{rst} = {1-reset}; {data} = {old}; {compare}
{edge}
{apply} = i; {compare}
{edge}"""
    code.append(f"""initial begin
for (i=0; i<{cases}; i=i+1) begin
{step}
end
$display("XDL_BIND_OK %0d",i);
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
    with tempfile.TemporaryDirectory(prefix="xdl-leaf-") as tmp:
        compile_model(text, [model], BENCH, Path(tmp))
        run = execute(["vvp", "sim"], tmp)
        require(f"XDL_BIND_OK {cases}" in run.stdout.splitlines(), "missing completion marker", "E_SIM")
    return {"status": "passed", "cases": cases}


def elaborate(text, models, top):
    """Also check all selected model files together under the actual root."""
    with tempfile.TemporaryDirectory(prefix="xdl-bound-") as tmp:
        compile_model(text, sorted(set(models)), top, Path(tmp))

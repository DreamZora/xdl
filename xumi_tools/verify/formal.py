"""Compare a Xumi build to a user specification. All widths are bit counts."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import tempfile

from ..ir import SIGNATURE_FORMATS, hierarchy


READ = {"sv": "read_verilog -sv", "v": "read_verilog",
        "rtlil": "read_rtlil", "gates": "read_rtlil"}

# A SAT model refutes each respective zero claim. For activation this is desired.
CHECKS = {
    "equivalence": ("-prove xumi_mismatch 0", "xumi_mismatch"),
    "assertion": ("-prove-asserts", "xumi_failed"),
    "activation": ("-prove xumi_hit 0", "xumi_hit"),
}


class Unknown(RuntimeError):
    """The solver did not establish either SAT or UNSAT."""


def run(command, *, cwd=None, stdin="", timeout=60):
    result = subprocess.run(command, input=stdin, cwd=cwd, capture_output=True,
                            text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{command[0]} exited {result.returncode}: {result.stderr[-2000:]}")
    return result.stdout


@dataclass(frozen=True)
class Interface:
    name: str
    inputs: dict[str, int]
    outputs: dict[str, int]
    clock: str | None = None
    reset: str | None = None

    @property
    def data(self):
        """All sampled inputs. The clock is implicit in Xumi --sim."""
        return {k: v for k, v in self.inputs.items() if k != self.clock}


def interface(command):
    sig = json.loads(run([*command, "--emit", "signature"]))
    inputs, outputs = ({k: v["width"] for k, v in sig[key].items()}
                       for key in ("inputs", "outputs"))
    module = sig["module"]
    for name in [module, *inputs, *outputs]:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name.startswith("xumi_"):
            raise ValueError(f"unsupported identifier {name!r}")
    if (not inputs or not outputs or sig["format"] not in SIGNATURE_FORMATS
            or module in {"Reference", "Monitor", "XumiCheck"}):
        raise ValueError("need a distinct Xumi module with inputs and outputs")
    ir = json.loads(run([*command, "--emit", "ir"]))
    _, definitions = hierarchy(ir)
    for unit in definitions.values():
        if unit.get("latch") or unit.get("memories") or len(unit["domains"]) > 1:
            raise ValueError("latches, memories and multiple domains are unsupported")
        for domain in unit["domains"].values():
            reset = domain["reset"] or {}
            if (domain["edge"] != "rising" or reset.get("mode") != "sync"
                    or not reset.get("active_high")):
                raise ValueError("require rising clock, active-high synchronous reset")
    if not sig["domains"]:
        return Interface(module, inputs, outputs)
    domain, = sig["domains"].values()
    return Interface(module, inputs, outputs, domain["clock"], domain["reset"]["signal"])


def wrapper(top):
    # Reference has the same interface as the DUT. Monitor observes *actual* outputs.
    pins = [f"input [{w-1}:0] {k}" for k, w in top.inputs.items()]
    pins += ["output xumi_mismatch", "output xumi_failed", "output xumi_hit"]
    lines = [f"module XumiCheck({', '.join(pins)});", "wire xumi_ok;"]
    shared = [f".{k}({k})" for k in top.inputs]
    for name, tag in ((top.name, "actual"), ("Reference", "expected")):
        for k, w in top.outputs.items():
            lines.append(f"wire [{w-1}:0] xumi_{tag}_{k};")
        connections = shared + [f".{k}(xumi_{tag}_{k})" for k in top.outputs]
        lines.append(f"{name} xumi_{tag}({', '.join(connections)});")
    monitor = shared + [f".{k}(xumi_actual_{k})" for k in top.outputs]
    monitor += [".xumi_trigger(xumi_hit)", ".xumi_ok(xumi_ok)"]
    lines.append(f"Monitor xumi_monitor({', '.join(monitor)});")
    difference = " || ".join(f"(xumi_actual_{k} != xumi_expected_{k})" for k in top.outputs)
    lines.extend([f"assign xumi_mismatch = {difference};",
                  "assign xumi_failed = xumi_hit && !xumi_ok;",
                  "always @* assert (!xumi_failed);", "endmodule"])
    return "\n".join(lines) + "\n"


def validate(top, design, flat):
    """Reject silent Verilog port resizing and state outside the sampling model."""
    inputs = {k: ("input", w) for k, w in top.inputs.items()}
    common = inputs | {k: ("output", w) for k, w in top.outputs.items()}
    observed = inputs | {k: ("input", w) for k, w in top.outputs.items()}
    observed.update(xumi_trigger=("output", 1), xumi_ok=("output", 1))
    for name, expected in [(top.name, common), ("Reference", common), ("Monitor", observed)]:
        ports = design["modules"][name]["ports"]
        actual = {k: (port["direction"], len(port["bits"])) for k, port in ports.items()}
        if actual != expected:
            raise ValueError(f"{name} interface mismatch: expected {expected}, got {actual}")
    validate_flat(top, flat)


def validate_flat(top, flat):
    """Check clocks, data and deterministic two-state cells after flattening."""
    module = flat["modules"]["XumiCheck"]
    clock = module["ports"][top.clock]["bits"] if top.clock else []
    for cell in module["cells"].values():
        kind = cell["type"]
        if re.search("latch|mem|assume|any|allconst|allseq|tribuf", kind, re.I):
            raise ValueError(f"unsupported cell {kind}")
        if "ff" in kind.lower():
            if kind in {"$dff", "$sdff", "$dffe", "$sdffe"}:
                pin = "CLK" if int(cell["parameters"]["CLK_POLARITY"], 2) else None
            elif kind == "$_DFF_P_" or re.fullmatch(r"\$_SDFF_P[PN][01]_", kind):
                pin = "C"
            else:
                pin = None
            if not clock or not pin or cell["connections"][pin] != clock:
                raise ValueError(f"unsupported clock or cell {kind}")
        else:
            pin = None
        for key, bits in cell["connections"].items():
            if key != pin and set(clock).intersection(bits):
                raise ValueError("clock used as data")
            if set(bits).intersection({"x", "z"}):
                raise ValueError("undefined bit in two-state model")


def program(top, target, steps):
    lines = [f"{READ[target]} dut", "read_verilog -sv spec.v",
             "read_verilog -formal -sv check.sv", "hierarchy -check -top XumiCheck",
             "proc", "chformal -lower", "check -assert", "write_json ports.json",
             "flatten", "opt_clean", "select -assert-count 1 t:$assert", "write_json flat.json"]
    for step in steps:
        # Yosys observes the state *entering* step n, before transition n.
        bounds = f"-seq {step} -set-at 1 {top.reset} 1 -prove-skip 1" if top.clock else ""
        for check, (goal, _) in CHECKS.items():
            lines.append(f"tee -o {check}.{step} sat {bounds} {goal} -show-ports -timeout 10")
    return "\n".join(lines) + "\n"


def proved(log):
    """Read the Yosys 0.52 SAT table. An unknown answer is never a proof."""
    if re.search(r"^(SAT .*timeout|Interrupted SAT solver: TIMEOUT!)", log, re.I | re.M):
        raise TimeoutError("Yosys SAT timed out")
    verdicts = re.findall(r"^SAT proof finished - (.*)$", log, flags=re.M)
    if verdicts == ["no model found: SUCCESS!"]:
        return True
    if verdicts == ["model found: FAIL!"]:
        return False
    raise Unknown(f"missing or ambiguous SAT verdict: {verdicts}")


def model(log, top, step, marker):
    if proved(log):
        return None
    frames = [{} for _ in range(step)]
    widths = top.inputs | {marker: 1}
    for line in log.splitlines():
        row = re.fullmatch(r"\s*(?:(\d+)\s+)?\\(\w+)\s+\S+\s+\S+\s+([01]+)\s*", line)
        if not row or row[2] not in widths:
            continue
        number, name, bits = row.groups()
        index = int(number or 1) - 1
        if (not 0 <= index < step or bool(number) != bool(top.clock)
                or len(bits) != widths[name] or name in frames[index]):
            raise RuntimeError(f"invalid witness row: {line}")
        frames[index][name] = int(bits, 2)
    if (any(frame.keys() != widths.keys() for frame in frames)
            or (top.clock and frames[0][top.reset] != 1)):
        raise RuntimeError("incomplete or inconsistent SAT witness")
    for end, frame in enumerate(frames, 1):
        if frame[marker] and (end > 1 or not top.clock):
            return [{k: row[k] for k in top.data} for row in frames[:end]]
    raise RuntimeError("no observed violation in SAT witness")


def verify(command, spec, *, target="sv", depth=8, yosys="yosys"):
    """Run all three checks. Sequential success is bounded to steps 2 through depth."""
    if target not in READ or type(depth) is not int or depth < 2:
        raise ValueError("unknown output format or depth below 2")
    top = interface(command)
    steps = range(2, depth + 1) if top.clock else [1]
    options = ["--no-source-comments"] if target in ("sv", "v") else []
    dut = run([*command, "--emit", target, *options])
    with tempfile.TemporaryDirectory(prefix="xumi-verify-") as tmp:
        work = Path(tmp)
        (work / "dut").write_text(dut)
        (work / "spec.v").write_text(Path(spec).read_text())
        (work / "check.sv").write_text(wrapper(top))
        (work / "verify.ys").write_text(program(top, target, steps))
        run([yosys, "-Q", "-T", "-s", "verify.ys"], cwd=work, timeout=120)
        validate(top, json.loads((work / "ports.json").read_text()),
                 json.loads((work / "flat.json").read_text()))
        checks = {}
        for check, (_, marker) in CHECKS.items():
            for step in steps:
                log = (work / f"{check}.{step}").read_text()
                trace = model(log, top, step, marker)
                if check in checks:
                    # Extending the bound imposes no extra assumptions. A shorter
                    # refutation must remain possible, though the model may differ.
                    if trace is None or len(trace) < checks[check]["step"]:
                        raise RuntimeError(f"inconsistent verdicts for {check} at step {step}")
                elif trace is not None:
                    if len(trace) != step:
                        raise RuntimeError(f"missed earlier witness for {check}")
                    status = "reached" if check == "activation" else "counterexample"
                    checks[check] = dict(status=status, step=step, inputs=trace)
            if check not in checks:
                if check == "activation":
                    status = "not_reached" if top.clock else "unreachable"
                else:
                    status = "bounded" if top.clock else "proved"
                checks[check] = dict(status=status)
    if checks["activation"]["status"] != "reached":
        if checks["assertion"]["status"] == "counterexample":
            raise RuntimeError("assertion failed without a reachable antecedent")
        checks["assertion"]["status"] = "uncovered"
    if any(result["status"] == "counterexample" for result in checks.values()):
        status = "counterexample"
    elif checks["activation"]["status"] != "reached":
        status = "uncovered"
    else:
        status = checks["equivalence"]["status"]
    return dict(module=top.name, target=target, status=status,
                first=steps[0], last=steps[-1], reset=top.reset, checks=checks)

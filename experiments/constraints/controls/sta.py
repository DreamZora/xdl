"""SG13G2 control checks. Keep absent, ineffective and violated checks distinct."""
import re

from ...stage10.constraints import ns
from .build import DFF, ICG

BITS = ("held[0]", "held[1]")
LIMITS = {"high": 0.75, "low": 1.25}  # Board requirements in ns, independent of Liberty.
RESET = {f"{bit}:{kind}" for bit in BITS for kind in ("recovery", "removal")}
GATE = {f"enable:{edge}:{kind}" for edge in ("rise", "fall") for kind in ("setup", "hold")}
PULSES = {f"{node}:{level}" for node in (*BITS, "enable") for level in LIMITS}
ALL = RESET | GATE | PULSES


def check_model(liberty):
    """Inspect only the known, digest-pinned SG13G2 Liberty layout."""
    for model in (DFF, ICG):
        _, _, body = liberty.partition(f"  cell ({model}) {{\n")
        cell = body.partition("\n  }")[0]
        if model == ICG and 'clock_gating_integrated_cell : "latch_posedge";' not in cell:
            raise ValueError(f"E_CTRL_MODEL: {ICG} expected latch_posedge")
        arcs = {"CLK": ["min_pulse_width"]}
        if model == ICG:
            arcs["GATE"] = ["setup_rising", "hold_rising"]
        else:
            arcs["RESET_B"] = ["recovery_rising", "removal_rising"]
        for pin, kinds in arcs.items():
            body = cell.partition(f"    pin ({pin}) {{\n")[2].partition("\n    }")[0]
            tables = re.findall(r"      timing \(\) \{\n(.*?)\n      }", body, re.S)
            for kind in kinds:
                parts = ['related_pin : "CLK";', f"timing_type : {kind};", "rise_constraint ("]
                if pin != "RESET_B":
                    parts.append("fall_constraint (")
                if sum(all(p in t for p in parts) for t in tables) != 1:
                    raise ValueError(f"E_CTRL_MODEL: {model}/{pin} {kind} relative to CLK")


def constraints(timing, mapping, scene):
    if (timing["format"] != "xumi-timing-v1" or timing["scenario"] != "default"
            or timing["unconstrained_io"] != ["clear_n"] or timing["unconstrained_clocks"]
            or timing["exceptions"] or timing["clock_bindings"] or timing["requirements"]
            or len(timing["clocks"]) != 1):
        raise ValueError("E_CTRL_INPUT: unsupported Timing IR or missing budgets")
    clock, = timing["clocks"]
    period, rise, fall = (ns(clock[k+"_ns"]) for k in ("period", "rise", "fall"))
    target = {"short_high": "0.25", "short_low": "9.75"}.get(scene, "5")
    if (clock["port"], clock["bit"], period, rise, fall) != ("c", 0, "10", "0", target):
        raise ValueError("E_CTRL_INPUT: wrong clock waveform")
    lines = [f"create_clock -name c -period {period} -waveform {{{rise} {fall}}} [get_ports c]"]
    required = {"d": ("input", 2), "enable": ("input", 1), "q": ("output", 2)}
    for budget in timing["io_budgets"]:
        port = budget["port"]
        if (budget["clock"] != "c" or budget["edge"] != "rising"
                or required.pop(port, None) != (budget["direction"], budget["width"])):
            raise ValueError(f"E_CTRL_INPUT: wrong reference or width for {port}")
        obj = port if port == "enable" else port + "[*]"
        for mode in ("min", "max"):
            value = ns(budget[mode + "_ns"])
            lines.append(f"set_{budget['direction']}_delay -clock c -{mode} {value} [get_ports {{{obj}}}]")
    if required:
        raise ValueError(f"E_CTRL_INPUT: missing budgets {sorted(required)}")
    early, late = (-1, 11) if scene in ("release", "cut") else (2, 3)
    lines.extend([f"set_input_delay -clock c -min {early} [get_ports clear_n]",
                  f"set_input_delay -clock c -max {late} [get_ports clear_n]",
                  "set_input_transition 0.1 [get_ports {clear_n enable d[*]}]",
                  "set_clock_transition 0.1 [get_clocks c]", "set_load 0.02 [get_ports {q[*]}]"])
    if scene != "native":
        for level, limit in LIMITS.items():
            lines.append(f"set_min_pulse_width -{level} {limit} [get_clocks c]")
    if scene == "cut":
        lines.append(f"set_false_path -from [get_ports clear_n] -to [get_pins {mapping[BITS[0]]}/RESET_B]")
    if scene == "override":
        lines.append(f"set_clock_gating_check -setup 6 -hold 7 [get_pins {mapping['enable']}/GATE]")
    return "\n".join(lines) + "\n"


def queries(mapping):
    for key in sorted(RESET | GATE):
        node, *edges, kind = key.split(":")
        edge = edges[0] if edges else "rise"
        mode = "min" if kind in ("removal", "hold") else "max"
        source, pin = ("enable", "GATE") if edges else ("clear_n", "RESET_B")
        yield key, source, edge, mode, f"{mapping[node]}/{pin}", kind


def script(mapping, scene):
    lines = ["read_liberty corner.lib", "read_verilog mapped.v", "link_design Stage",
             f"read_sdc {scene}.sdc", "check_setup -verbose", "report_clock_properties"]
    options = "-digits 6 -no_line_splits"
    for key, source, edge, mode, pin, _ in queries(mapping):
        lines += [f"puts {{CHECK {key}}}", f"report_checks -{edge}_from [get_ports {source}] "
                  f"-to [get_pins {pin}] -path_delay {mode} {options}"]
    pins = " ".join(p + "/CLK" for p in mapping.values())
    targets = "" if scene == "default" else f" [get_pins {{{pins}}}]"
    lines += ["puts {PULSES}", f"report_pulse_width_checks {options}{targets}", "puts {END}"]
    return "\n".join(lines) + "\n"


def checked(key, slack, status):
    if status != ("VIOLATED" if float(slack) < 0 else "MET"):
        raise ValueError(f"E_CTRL_EVIDENCE: {key} slack {slack} {status}")
    return float(slack)


def parse(log, mapping, scene):
    if re.search(r"(?:Warning|Error):", log):
        raise ValueError("E_CTRL_TOOL: OpenSTA diagnostic")
    head, *reports = log.split("CHECK ")
    target = {"short_high": "0.25", "short_low": "9.75"}.get(scene, "5.00")
    if (re.findall(r"^c\s+(\S+)\s+(\S+)\s+(\S+)$", head, re.M) != [("10.00", "0.00", target)]
            or len(reports) != 8 or not log.rstrip().endswith("END")):
        raise ValueError("E_CTRL_EVIDENCE: wrong waveform, missing check or truncated log")
    reports[-1], _, pulses = reports[-1].partition("PULSES\n")
    if not pulses:
        raise ValueError("E_CTRL_EVIDENCE: missing pulse report")
    result = {}
    for query, report in zip(queries(mapping), reports, strict=True):
        key, source, edge, mode, pin, kind = query
        if not report.startswith(key+"\n"):
            raise ValueError(f"E_CTRL_EVIDENCE: expected {key}")
        if report.split("\n", 1)[1].strip() == "No paths found.":
            continue
        gate = source == "enable"
        cell = pin.split("/")[0]
        model = ICG if gate else DFF
        end = ("rising clock gating-check end-point clocked by c" if gate
               else f"{kind} check against rising-edge clock c")
        arrow = "^" if edge == "rise" else "v"
        expected = [f"Startpoint: {source} (input port clocked by c)",
                    f"Endpoint: {cell} ({end})", f"Path Type: {mode}",
                    f"{arrow} {source} (in)", f"{arrow} {pin} ({model})",
                    f"^ {cell}/CLK ({model})", f"library {kind} time"]
        slacks = re.findall(r"(-?\d+\.\d{6})\s+slack \((\w+)\)", report)
        if len(slacks) != 1 or any(report.count(token) != 1 for token in expected):
            raise ValueError(f"E_CTRL_EVIDENCE: {key} wrong clock, endpoint, edge, check or slack")
        result[key] = checked(key, *slacks[0])
    names = {cell + "/CLK": node for node, cell in mapping.items()}
    for line in pulses.strip().splitlines():
        if (line in ("", "END") or line.startswith("-") or
                line.strip().startswith(("Required ", "Pin "))):
            continue
        row = re.fullmatch(r"(\S+) \((high|low)\)\s+" + r"(-?\d+\.\d{6})\s+" * 3 + r"\((\w+)\)", line)
        if not row or row[1] not in names:
            raise ValueError(f"E_CTRL_EVIDENCE: unexpected pulse row {line}")
        pin, level, required, actual, slack, status = row.groups()
        key = f"{names[pin]}:{level}"
        if (key in result or float(required) != LIMITS[level]
                or abs(float(actual) - float(required) - float(slack)) > 0.000002):
            raise ValueError(f"E_CTRL_EVIDENCE: {key} duplicate, wrong requirement or slack")
        result[key] = checked(key, slack, status)
    return result

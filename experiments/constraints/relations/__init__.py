"""P0 board relations on the two asynchronous sides of the 8c event channel."""
from pathlib import Path
import tomllib

HERE = Path(__file__).resolve().parent
SCENARIOS = tomllib.loads((HERE / "scenarios.toml").read_text())
# Each triple names the physical launch alias and two synchronization stages.
CHAINS = {
    "request": ("link$req", "xumi$link$req_sync$meta", "link$req_sync"),
    "acknowledge": ("link$ack", "xumi$link$ack_sync$meta", "link$ack_sync"),
    "writer_up": ("link$writer_up", "xumi$link$writer_seen$meta", "link$writer_seen"),
    "reader_up": ("link$reader_up", "xumi$link$reader_seen$meta", "link$reader_seen"),
}
WAIVABLE = {"request", "acknowledge"}
CHECKS = [(name, stage, kind) for name in CHAINS for stage in (1, 2) for kind in ("min", "max")]


def require(condition, code, detail):
    if not condition:
        raise ValueError(f"E_REL_{code}: {detail}")


def bind(name, spec, timing):
    """A downstream clock requirement does not independently create a primary."""
    shared = {"board", "timing", "source", "target"}
    extras = {"unknown": set(), "asynchronous": {"waive", "reason"},
              "generated": {"source_pin", "output_pin", "divide_by"}}
    require(name in extras and set(spec) == shared | extras[name], "SCHEMA", name)
    board = "divided" if name == "generated" else "inputs"
    require(spec["board"] == board and spec["timing"] == board+".xumt", "BOARD", name)
    require((spec["source"], spec["target"]) == ("clk_src", "clk_dst"), "SOURCE", name)
    require(timing["level"] == "L0" and timing["instance"] == "EventBridge"
            and timing["clock_relations"] == "unverified" and timing["sta"] == "not_run"
            and not timing["unconstrained_clocks"] and not timing["exceptions"], "SNAPSHOT", name)
    clocks = {c["port"]: c for c in timing["clocks"]}
    require(len(timing["clocks"]) == 2 and clocks.keys() == {"clk_src", "clk_dst"}, "CLOCKS", name)
    if name == "generated":
        require((spec["source_pin"], spec["output_pin"]) == ("divider/CLK", "divider/Q"),
                "PINS", name)
        require(type(spec["divide_by"]) is int and spec["divide_by"] == 2, "RATIO", name)
    if name == "asynchronous":
        required = {key: f"EventBridge.{a} -> EventBridge.{b}"
                    for key, (a, b, _) in CHAINS.items() if key in WAIVABLE}
        require(isinstance(spec["reason"], str) and spec["reason"].strip()
                and spec["waive"] == required, "SCOPE", name)
    periods = dict(clk_src=10, clk_dst=10*spec.get("divide_by", 1))
    for line, (key, period) in enumerate(periods.items(), 2):
        clock = clocks[key]
        require((clock["bit"], clock["direction"], clock["period_ns"], clock["rise_ns"],
                 clock["fall_ns"], clock["frequency_hz"]) ==
                (0, "input", str(period), "0", str(period//2), str(10**9//period)), "WAVEFORM", key)
        require(len(clock["sources"]) == 1 and clock["sources"][0]["file"] == spec["timing"]
                and clock["sources"][0]["line"] == line, "ORIGIN", key)
    return clocks


def sdc(spec, clocks, pins):
    lines = []
    for port in ("clk_src", "clk_dst"):
        if port == spec["target"] and "divide_by" in spec:
            lines.append(f"create_generated_clock -name {port} -source [get_pins {spec['source_pin']}]"
                         f" -divide_by {spec['divide_by']} [get_pins {spec['output_pin']}]")
        else:
            c = clocks[port]
            lines.append(f"create_clock -name {port} -period {c['period_ns']} "
                         f"-waveform {{{c['rise_ns']} {c['fall_ns']}}} [get_ports {port}]")
    for key in spec.get("waive", {}):
        src, dst, _ = pins[key]
        # This OpenSTA accepts a CLK pin as the launch selector of a false path.
        lines.append(f"set_false_path -from [get_pins bridge/{src}/CLK] -to [get_pins bridge/{dst}/D]")
    return "\n".join(lines)+"\n"

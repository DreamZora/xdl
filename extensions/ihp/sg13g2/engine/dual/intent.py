"""Use L0 I/O budgets and explicitly reviewed project relations, never name heuristics."""
from decimal import Decimal

from ..clockpaths import model
from ..timing import identifier, ns, require


def validate(graph, meta):
    missing = []
    for path, key in meta["paths"].items():
        unit = graph.get("definitions", {meta["top"]: graph})[key]
        for group, reason in (("memories", "memory timing arcs"), ("latch", "level-sensitive paths")):
            if unit.get(group):
                missing.append(f"{path}: {reason}")
        for name, domain in unit.get("domains", {}).items():
            if domain["edge"] != "rising":
                missing.append(f"{path}.{name}: {domain['edge']} clock")
            if domain["reset"] and domain["reset"]["mode"] != "sync":
                missing.append(f"{path}.{name}: {domain['reset']['mode']} reset recovery/removal")
    require(not missing, "E_UNMODELED", ", ".join(missing))


def resolve(meta, graph, spec):
    validate(graph, meta)
    relation = dict(spec)
    resets = relation.pop("resets", {})
    require(isinstance(resets, dict), "E_BUDGET", "expected reset budget table")
    if relation.get("kind") == "related":
        reason = relation.pop("reason", None)
        require(isinstance(reason, str) and reason.strip(), "E_RELATION", "state the common phase reference")
        # Both clocks are direct primary inputs. No divider is inserted by this task.
        relation["kind"] = "unknown"
    require(relation.get("kind") in ("unknown", "asynchronous"), "E_RELATION", "expected two primary clocks")
    timing = meta["timing"]
    clocks = model.clocks(dict(meta, timing=dict(timing, io_budgets=[])), relation)
    chains = model.chains(meta, graph, clocks, relation)
    signals = meta["definitions"][meta["top"]]["signals"]
    expected = {identifier(k) for k, v in signals.items() if v["role"] in ("input", "output")} - clocks.keys()
    reset_names = {name for name in expected if signals[name]["usage"] == "reset"}
    # One owner per reset pin. An uncovered data input can never be supplied
    # by a reset table, even if its synthesized logic looks like a clear.
    require(set(resets) <= reset_names and set(resets) == set(timing["unconstrained_io"]),
            "E_BUDGET", f"expected one budget per port, missing in timing: {timing['unconstrained_io']}, "
            f"scenario resets: {sorted(resets)}")
    budgets, controls = [], []
    for row in timing["io_budgets"]:
        name = row["port"]
        require(name in expected and row.get("reset", False) is (name in reset_names),
                "E_BUDGET", f"{name}: budget role does not match the hardware")
        if name in reset_names:
            roots = graph.get("definitions", {meta["top"]: graph})[meta["top"]]["domains"]
            users = [d for d in roots.values() if d["reset"] and d["reset"]["signal"] == name]
            require(len(users) == 1 and users[0]["clock"] == row["clock"]
                    and users[0]["reset"]["active_high"] is row.get("active_high")
                    and row.get("clocked_memories") == 0 and type(row.get("register_bits")) is int
                    and row["register_bits"] > 0, "E_RESET", name)
            controls.append(row)
        else:
            budgets.append(row)
    for name, row in resets.items():
        require(isinstance(row, dict) and row.keys() == {"clock", "min_ns", "max_ns"}
                and all(isinstance(value, str) for value in row.values()), "E_BUDGET", name)
        controls.append(dict(port=name, direction="input", edge="rising", width=1, **row))

    def declaration(row):
        source = signals[row["port"]]["source"]
        return source["line"], source["column"], row["port"]

    budgets.extend(sorted(controls, key=declaration))
    ports = {}
    for io in budgets:
        name = io["port"]
        signal = signals[name]
        require(name in expected and io["direction"] == signal["role"] and signal["msb"] + 1 == io["width"]
                and io["clock"] in clocks and io["edge"] == "rising", "E_BUDGET", name)
        expected.remove(name)
        lo, hi = [ns(io[field + "_ns"]) for field in ("min", "max")]
        require(Decimal(lo) <= Decimal(hi), "E_BUDGET", name)
        for i in range(io["width"]):
            label = name if io["width"] == 1 else f"{name}[{i}]"
            ports[label] = dict(direction=io["direction"], clock=io["clock"], min=lo, max=hi,
                                reset=name in reset_names)
    require(not expected, "E_BUDGET", f"missing IO budget: {sorted(expected)}")
    return clocks, chains, ports


def cuts(chains):
    for chain in chains:
        if chain["waived"]:
            a, b, _ = chain["cells"]
            yield f"{a}/Q", f"{b}/D"


def sdc(report):
    lines = []
    for name, c in report["clocks"].items():
        lines.append(f"create_clock -name {name} -period {c['period']} "
                     f"-waveform {{{c['rising']} {c['falling']}}} [get_ports {{{name}}}]")
    tool = report["settings"]
    for pin, io in report["ports"].items():
        port = f"[get_ports {{{pin}}}]"
        for mode in ("min", "max"):
            lines.append(f"set_{io['direction']}_delay -clock {io['clock']} -{mode} {io[mode]} {port}")
        if io["direction"] == "input":
            lines.append(f"set_input_transition {ns(tool['input_transition_ns'])} {port}")
        else:
            lines.append(f"set_load {ns(tool['output_load_pf'])} {port}")
    for start, end in cuts(report["chains"]):
        lines.append(f"set_false_path -from [get_pins {start[:-1]}CLK] -to [get_pins {end}]")
    return "\n".join(lines) + "\n"

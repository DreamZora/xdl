"""Read back the seven sources, instance connections and four delivered artifacts."""
from hashlib import sha256
import json

from ...rtl_map.audit import audit, require, token
from ...stage7a.runner import invoke, success
from ...stage8a.tracking import DIRECT, FORMATS, _contains, _locations
from ..__main__ import digest

CLOCK = dict(clk="clk", rst_n="rst_n")


def connections():
    """One call per definition site. The 16 copies of Pe share the mul site."""
    yield "TinyTpu", "inputs4", "Input4", dict(CLOCK, start="start", a_in="a_in", b_in="b_in")
    yield "TinyTpu", "ctrl", "Controller4", dict(
        CLOCK, start="start", a_buf="inputs4.a_buf", b_buf="inputs4.b_buf")
    yield "TinyTpu", "array4", "Array4", dict(
        CLOCK, load_weight="ctrl.load_weight", act_west="ctrl.act_west", weight_col="ctrl.weight_col")
    yield "TinyTpu", "results", "Result4", dict(
        CLOCK, done="ctrl.done", psum_south="array4.psum_south", fsm_state="ctrl.fsm_state",
        stream_cyc="ctrl.stream_cyc", drain_cyc="ctrl.drain_cyc")
    for r in range(4):
        for c in range(4):
            yield "Array4", f"pe{r}{c}", "Pe", dict(
                CLOCK, load_weight=f"load{c}", weight_in=f"row_weight{r}",
                act_in=f"pe{r}{c-1}.act_out" if c else f"west{r}",
                psum_in=f"pe{r-1}{c}.psum_out" if r else "0")
    yield "Pe", "mul", "Mul8", dict(a="act_in", b="weight")


def check_call(src, name, call, inputs):
    pins = call["pins"]
    start = call["source"]["line"]
    require(token(src, call["source"]) == name, f"{name} instance")
    require({k for k, v in pins.items() if v["direction"] == "input"} == inputs.keys(),
            f"{name} input inventory")
    for port, item in pins.items():
        label = f"{name}.{port}"
        if port not in inputs:
            require(item["direction"] == "output" and item["wire"] == label, label)
            continue
        signal = inputs[port]
        require(item["references"] == ([] if signal == "0" else [signal]), label)
        formal, actual = item["source"], item["actual"]
        n = formal["line"]
        # All TinyTpu actuals are simple signals or zero. A field's token is
        # just its last identifier, so also check the entire parent expression.
        require(start <= n == actual["line"] and ")" not in "".join(src[start-1:n-1])
                and token(src, formal) == port and token(src, actual) == signal.split(".")[-1]
                and src[n-1][formal["end_column"]-1:actual["end_column"]-1].replace(" ", "")
                == "=" + signal,
                f"{label} binding")
        for target in ("sv", "v"):
            require(item[target]["line"] == call[target]["line"], f"{target} {label} call")


def check_update(src, rtl, name, update):
    pos = update["source"]
    n = pos["line"]
    require(n > 0 and src[n-1].strip().startswith(f"next {name} = "), f"{name} update")
    for target, lines in rtl.items():
        line = lines[update[target]["line"]-1].strip()
        require(line.startswith(f"{name} <= ") and line.endswith(f"// xumi:{n}:{pos['column']}"),
                f"{target} {name} update")
    return dict(xumi=n, **{k: update[k]["line"] for k in FORMATS})


def check_map(work, command, hardware):
    def emit(target):
        return success(invoke(work, command, "--emit", target))

    text = emit("netmap")
    mapping = json.loads(text)
    paths = {"TinyTpu": "TinyTpu"}
    for owner, name, child, _ in connections():
        for parent in [p for p, symbol in paths.items() if symbol == owner]:
            paths[f"{parent}.{name}"] = child
    require(mapping["format"] == "xumi-netmap-v1" and mapping["top"] == "TinyTpu"
            and mapping["paths"] == paths, "TinyTpu instance paths")
    units = mapping["definitions"]
    require(set(units) == set(paths.values()), "TinyTpu definitions")
    sources = {f"{symbol}.xdl": digest(work / f"{symbol}.xdl") for symbol in units}
    require(mapping["sources"] == sources, "stale TinyTpu sources")
    for target in FORMATS:
        require(mapping["outputs"][target]["sha256"] == hardware[target]["sha256"],
                f"stale {target} hardware")

    # Re-export from the same inputs. The RTL audit reads source and RTL
    # tokens against IR. The two netlist audits follow every Q bit in order.
    artifacts = {k: json.loads(emit(k)) for k in ("map", "ir", "timing")}
    artifacts.update(sv=emit("sv"), v=emit("v"))
    locations = audit(work, artifacts)
    for key, value in artifacts["map"].items():
        if key != "format":
            _contains(mapping[key], value, key)
    for target in DIRECT:
        locations[target] = _locations(work, mapping, emit(target), target, False)

    src = {symbol: (work / f"{symbol}.xdl").read_text().splitlines() for symbol in units}
    rtl = {k: artifacts[k].splitlines() for k in ("sv", "v")}
    counts = {}
    for owner, name, child, inputs in connections():
        call = units[owner]["instances"][name]
        require(call["definition"] == child, f"{owner}.{name} definition")
        check_call(src[owner], name, call, inputs)
        counts[owner] = counts.get(owner, 0) + len(inputs)
    updates = {}
    for symbol, unit in units.items():
        require(unit["source"] == symbol + ".xdl", f"{symbol} source")
        for reg, signal in unit["signals"].items():
            if signal["role"] == "reg":
                updates[f"{symbol}.{reg}"] = check_update(
                    src[symbol], rtl, reg, signal["drivers"]["next"])
    require(len(updates) == 27, "register inventory")
    keys = ("Input4.a_store", "Controller4.done_pulse", "Array4.load_col_oh", "Pe.result", "Result4.c33")
    return dict(sha256=sha256(text.encode()).hexdigest(), paths=len(paths), sources=sources,
                input_sites=counts, locations=locations, updates=len(updates),
                next_lines={key: updates[key] for key in keys})

"""Replay independent Xumi vectors and clock events through Clang and Icarus."""

from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from .cases_flow import buffer, pipeline
from .cases_fsm import arbiter
from .check import packed
from .frontend import compile_source
from .ir import width
from .native import Native, cycle_events
from .probes import mutate, source
from .suite import VARIANTS, cases
from .verify_rtl import run


def suite():
    configs = vectors = events = checks = 0
    for circuit, params, samples in cases():
        for variant in VARIANTS:
            design = compile_source(source(circuit, variant), params)
            if design.variant != variant:
                raise AssertionError(f"{circuit}: expected {variant}, got {design.variant}")
            try:
                model = Native(design)
                trace = cycle_events(design, samples)
                batch = model.prepare(trace)
                model.check(batch)
            except (AssertionError, ValueError, RuntimeError) as exc:
                raise RuntimeError(f"{circuit}/{variant}.xum {params}: {exc}") from exc
            configs += 1
            vectors += len(samples)
            events += batch.length
            checks += batch.checked
    if (configs, vectors) != (108, 11238):
        raise AssertionError(f"incomplete inventory: {configs} configs, {vectors} vectors")
    print(f"Native: {configs} configurations, {vectors} vectors, {events} events, {checks} observations")


def edges(mode):
    pins = dict(clk=0, rst_n=0, enable=1, d=1)
    yield pins.copy(), None
    for clk in (1, 0):
        pins["clk"] = clk
        yield pins.copy(), None if clk and mode == "falling" else {"q": 0}
    q = 0
    for a, b in product(range(8), repeat=2):
        for clk, code in ((1, a), (0, b)):
            pins.update(rst_n=code >> 2, enable=code >> 1 & 1, d=code & 1)
            yield pins.copy(), {"q": q}
            pins["clk"] = clk
            if mode == "both" or clk == (mode == "rising"):
                if not pins["rst_n"]:
                    q = 0
                elif pins["enable"]:
                    q = pins["d"]
            yield pins.copy(), {"q": q}


def latch(mode):
    opened = int(mode == "high")
    for enable, data, q in ((1, 1, 1), (1, 0, 0), (1, 1, 1), (0, 1, 1),
                            (0, 0, 1), (1, 0, 0), (0, 0, 0), (0, 1, 0), (1, 1, 1)):
        yield {"gate": opened if enable else 1 - opened, "d": data}, {"q": q}


def level():
    pins = dict(clk_src=0, clk_dst=1, rst_src=1, rst_dst_n=1, data_in=1)

    def sample(held, seen, **changes):
        pins.update(changes)
        return pins.copy(), dict(held_out=held, seen_out=seen)

    def receive(held, *seen):
        for expected in seen:
            yield sample(held, expected, clk_dst=0)
            yield sample(held, expected, clk_dst=1)

    yield pins.copy(), None
    pins["rst_dst_n"] = 0
    yield pins.copy(), None
    yield sample(0, 0, clk_src=1)
    yield sample(0, 0, rst_src=0, clk_src=0)
    yield sample(1, 0, clk_src=1)
    yield sample(1, 0, rst_dst_n=1)
    yield from receive(1, 0, 0, 0, 1)
    # Simultaneous active edges. The destination must sample the old source.
    yield sample(1, 1, clk_src=0, data_in=0)
    yield sample(0, 1, clk_src=1, clk_dst=0)
    yield sample(0, 1, clk_dst=1)
    yield from receive(0, 1, 0)
    # A pulse entirely between destination edges must be missed.
    for value in (1, 0):
        yield sample(0 if value else 1, 0, clk_src=0, data_in=value)
        yield sample(value, 0, clk_src=1)
    yield from receive(0, 0, 0, 0)
    yield sample(0, 0, clk_src=0, data_in=1)
    yield sample(1, 0, clk_src=1)
    yield from receive(1, 0, 1)
    # Assert with both clocks stopped. Interrupt and restart release.
    yield sample(1, 0, rst_dst_n=0)
    yield sample(1, 0, rst_dst_n=1)
    yield from receive(1, 0)
    yield sample(1, 0, rst_dst_n=0)
    yield sample(1, 0, rst_dst_n=1)
    yield from receive(1, 0, 0, 0, 1)
    yield sample(1, 1, rst_src=1, clk_src=0)
    yield from receive(1, 1)
    yield sample(0, 1, clk_src=1)
    yield from receive(0, 1, 0)


def icarus(work, design, events):
    inputs = {name: width(kind) for name, kind in design.inputs.items()}
    outputs = {name: width(kind) for name, kind in design.outputs.items()}
    lines = ["module tb;"]
    for direction, ports in (("logic", inputs), ("wire", outputs)):
        lines += [f"{direction} [{bits-1}:0] {name};" for name, bits in ports.items()]
    lines += [f"{design.name} dut(.*);", "initial begin"]
    pins, observed = ", ".join(inputs), ", ".join(outputs)
    for index, (values, expected) in enumerate(events, 1):
        bits = packed(inputs, values)
        lines.append(f"{{{pins}}} = {len(bits)}'b{bits}; #1;")
        if expected is not None:
            bits = packed(outputs, expected)
            lines.append(f"if ({{{observed}}} !== {len(bits)}'b{bits}) "
                         f'$fatal(1, "event {index}: got %b expected {bits}", {{{observed}}});')
    lines += ['$display("PASS");', "$finish;", "end", "endmodule"]
    (work / "dut.sv").write_text(design.rtl(simulation=True))
    (work / "tb.sv").write_text("\n".join(lines))
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
    if "PASS" not in run(work, "vvp", "sim").splitlines():
        raise RuntimeError("incomplete Icarus replay")


def clock_cases(work):
    for name in ("rising", "falling", "both", "high", "low", "level"):
        design = compile_source(source("clocks", name))
        trace = level() if name == "level" else latch(name) if name in ("high", "low") else edges(name)
        events = list(trace)
        model = Native(design)
        model.check(model.prepare(events))
        actual = model.run(events)
        if actual != [expected for _, expected in events]:
            raise AssertionError(f"{name}: incorrect initialization boundary")
        icarus(work, design, events)
        if name == "level":
            # Swap source and receiver block order, preserving domain ownership.
            text = source("clocks", name)
            header, src = text.split("    sync src {")
            sender, receiver = src.split("    sync dst {")
            reverse = header + "    sync dst {" + receiver.rstrip()[:-1] + "    sync src {" + sender + "}"
            reordered = compile_source(reverse)
            if Native(reordered).run(events) != actual:
                raise AssertionError("domain block order changed coincident-edge sampling")
            icarus(work, reordered, events)
        print(f"{name}: {len(events)} events passed in native and Icarus")


def fault_cases():
    for circuit, old, new, samples, event, port in (
        ("pipeline", "drive valid_out = v2", "drive valid_out = v1", pipeline(8), 8, "valid_out"),
        ("arbiter", "drive grant_a = won_a", "drive grant_a = won_b", arbiter(), 5, "grant_a"),
        ("elastic", "full ? payload : 0", "(full & (valid_in | !ready_out)) ? payload : 0",
         buffer(8, 1), 31, "data_out"),
    ):
        d = compile_source(mutate(source(circuit, "next"), old, new))
        model = Native(d)
        try:
            model.check(model.prepare(cycle_events(d, samples)))
        except AssertionError as exc:
            if f"event {event}: {port}=" not in str(exc):
                raise
            print(f"{circuit} fault detected at {exc}")
        else:
            raise AssertionError(f"{circuit}: mutation escaped")


def isolation():
    design = compile_source(source("clocks", "high"))
    model = Native(design)
    # Start each independent trace with a closed, uninitialized latch.
    a = [({"gate": 0, "d": 0}, None), ({"gate": 1, "d": 1}, {"q": 1})]
    b = [({"gate": 0, "d": 0}, None), ({"gate": 1, "d": 0}, {"q": 0})]
    for trace in (a, b, a):
        if model.run(trace) != [None, trace[-1][1]]:
            raise AssertionError("unexpected state during A/B/A reuse")
    batch = model.prepare(a)
    model.check(batch, repeats=3)
    for operation, message in (
        (lambda: model.check(batch, repeats=0), "positive repeat"),
        (lambda: model.check(model.prepare(a[:1])), "no observations"),
        (lambda: model.prepare([]), "empty event"),
        (lambda: model.prepare([(a[0][0], {"q": 0})]), "unknown state"),
        (lambda: Native(design).check(batch), "model mismatch"),
    ):
        try:
            operation()
        except ValueError as exc:
            if message not in str(exc):
                raise
        else:
            raise AssertionError(f"missing rejection for {message}")
    print("Native: A/B/A isolation, empty, uninitialized and foreign batches checked")


def boundaries():
    for bits in (1, 8, 33, 65, 129):
        d = compile_source(source("adder", "next"), {"W": bits})
        maximum = (1 << bits) - 1
        trace = []
        for a, b in product((0, 1, maximum >> 1, maximum), repeat=2):
            for cin in (0, 1):
                carry, low = divmod(a + b + cin, maximum + 1)
                trace.append((dict(a=a, b=b, cin=cin), dict(sum_out=low, carry=carry)))
        model = Native(d)
        model.check(model.prepare(trace))
    print("Adder: 1/8/33/65/129-bit unsigned inputs and carries passed")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        clock_cases(Path(tmp))
    fault_cases()
    isolation()
    boundaries()
    suite()

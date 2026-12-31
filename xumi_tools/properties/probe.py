"""Sample internal Verilog nets without adding outputs to the Xumi design."""
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..replay import pack
from ..verify.formal import run
from ..wiring.check import internal


def _name(entry):
    # Only compiler-verified spellings reach the testbench. The space after
    # an escaped Verilog keyword is significant, even before a dot or comma.
    name = entry["v"]["name"]
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9$]*|\\[a-zA-Z_][a-zA-Z_0-9$]* ", name):
        raise ValueError(f"unsupported Verilog identifier {name!r}")
    return name


def _resolve(mapping, path):
    root, *parts = internal(path).split(".")
    if root != mapping["top"] or not parts:
        raise ValueError(f"expected {mapping['top']}.<instance>.<signal> or {mapping['top']}.<signal>")
    symbol = mapping["paths"][root]
    unit = mapping["definitions"][symbol]
    reference = ["dut"]
    try:
        for alias in parts[:-1]:
            child = unit["instances"][alias]
            reference.append(_name(child))
            symbol = child["definition"]
            unit = mapping["definitions"][symbol]
        signal = unit["signals"][parts[-1]]
    except KeyError as exc:
        raise ValueError(f"unknown probe {path!r} at {exc}") from exc
    reference.append(_name(signal))
    return ".".join(reference), dict(definition=symbol, file=unit["source"], **signal["source"],
                                     width=signal["msb"] - signal["lsb"] + 1, role=signal["role"])


def _bench(top, unit, refs, count):
    # Check the DUT-side stimulus, clock and every public output at the
    # same instant as the probes, including values just before a reset.
    pins = unit["signals"]
    width = sum(top.data.values())
    connections = [f".{_name(pins[top.clock])}(clk)"]
    end = width
    for pin, size in top.data.items():
        connections.append(f".{_name(pins[pin])}(data[{end-1}:{end-size}])")
        end -= size
    public = ", ".join("dut." + _name(pins[k]) for k in top.inputs | top.outputs)
    show = f'$display("%b %b", {{{public}}}, {{{", ".join(refs)}}});'
    return f"""module xumi_probe;
    reg clk;
    reg [{width-1}:0] data;
    reg [{width-1}:0] rows[0:{count-1}];
    integer i;
    {_name(unit)} dut({', '.join(connections)});
    initial begin
        $readmemb("inputs.txt", rows);
        clk = 0;
        for (i = 0; i < {count}; i = i + 1) begin
            data = rows[i];
            #1; if (i > 0) {show}
            #1; clk = 1;
            #1; {show}
            #1; clk = 0;
        end
    end
endmodule
"""


def probe(command, top, frames, paths):
    """Observe a verify.trials.simulate trace by independently replaying its inputs."""
    if not paths or not frames or not top.clock or not top.reset:
        raise ValueError("probes require paths and a synchronous trace")
    if len(set(map(internal, paths))) != len(paths):
        raise ValueError("duplicate probe path")
    with TemporaryDirectory(prefix="xumi-probe-") as tmp:
        work = Path(tmp)
        rtl, netmap = work / "dut.v", work / "map.json"
        run([*command, "--emit", "v", "-o", rtl])
        run([*command, "--emit", "netmap", "-o", netmap])
        checked = json.loads(run([*command, "--verify-map", netmap, "--verify-v", rtl]))
        if checked != dict(ok=True, top=top.name, verified=["map", "v"]):
            raise RuntimeError("could not verify Verilog and probe mapping")
        mapping = json.loads(netmap.read_text())
        unit = mapping["definitions"][mapping["paths"][top.name]]
        refs, metadata = zip(*(_resolve(mapping, path) for path in paths))
        signals = dict(zip(paths, metadata))
        (work / "tb.v").write_text(_bench(top, unit, refs, len(frames)))
        with (work / "inputs.txt").open("w") as data:
            for frame in frames:
                print(pack(frame.inputs, top.data), file=data)
        run(["iverilog", "-g2005", "-s", "xumi_probe", "-o", "sim", "dut.v", "tb.v"], cwd=work)
        lines = run(["vvp", "sim"], cwd=work).splitlines()

    if len(lines) != len(frames) * 2 - 1:
        raise RuntimeError("incomplete or unexpected Icarus output")
    total = sum(info["width"] for info in metadata)
    samples, trace = [], iter(lines)
    for frame in frames:
        row = dict(sample=frame.step, before=None)
        for phase in ("before", "after"):
            pins = getattr(frame, phase)
            if pins is None:
                continue
            values = frame.inputs | {top.clock: int(phase == "after")} | pins
            public, _, observed = next(trace).partition(" ")
            if public != pack(values, top.inputs | top.outputs) or len(observed) != total:
                raise RuntimeError(f"Icarus trace mismatch at sample {frame.step} {phase}")
            result = {}
            start = 0
            for name, info in signals.items():
                end = start + info["width"]
                bits = observed[start:end]
                if not re.fullmatch("[01]+", bits):
                    raise ValueError(f"unknown {name} at sample {frame.step} {phase}: {bits}")
                result[name] = int(bits, 2)
                start = end
            row[phase] = result
        samples.append(row)
    return dict(engine="iverilog", signals=signals, samples=samples)

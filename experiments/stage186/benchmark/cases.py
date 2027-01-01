"""Stage the original boardless inputs. No decoder is used for measurement."""
from collections import Counter
import json

from experiments.stage175.native import check as ice
from experiments.stage181.native import check as gm
from experiments.stage183.physical import native_images as audit
from experiments.stage175.native.verify import require

PARTS = {"ice40": ice.PACKAGES, "gatemate": {gm.PART: gm.PACKAGE}}
SEEDS = (1, 7, 41)
LUT = "single_lut"
FILES = ("circuit.json", "layout.json", "image.bit")


def workloads(part):
    yield LUT
    if part == gm.PART:
        yield from ("pulse_count", "masked_bank")
    else:
        yield from ("counter", "workload")
    if part in audit.TARGETS:
        yield from audit.VARIANTS


def stage(source, part, package, name):
    source.mkdir(parents=True)
    if name in audit.VARIANTS:
        audit.inputs(source, part, name)
        return ["physical/build.toml"]
    if name == LUT:
        if part == gm.PART:
            mapping = gm.signature(gm.HERE / "pulse_count.pins.json")
            pads = [mapping[k] for k in ("rst", "en", "q[0]")]
        else:
            pads = ice.PADS[part][1:4]
        pins = dict(zip(("a", "b", "q"), pads, strict=True))
        ice.write(source / "pins.json", dict(part=part, package=package, pins=pins))
        (source / "xor_gate.xum").write_text(
            "module xor_gate(in a: bit, in b: bit, out q: bit) { drive q = a ^ b }\n")
        return ["xor_gate.xum"]
    if part == gm.PART:
        gm.fixture(name, source)
        return [f"{name}.toml"]

    pins, case = ice.fixture(source, part, name)
    ice.write(source / "pins.json", dict(part=part, package=package, pins=pins))
    args = [case.filename, *case.args]
    if case.module != "TraceTop":
        # Same external clocks as stage175.native.check.run_case.
        mhz = {"hx1k": 25, "hx8k": 100, "up5k": 20}[part]
        clocks = ("clk", "probe") if case.multiply else ("clk",)
        timing = "".join(f"    clock {clk} = {mhz}MHz\n" for clk in clocks)
        (source / "board.xumt").write_text(f"timing for {case.module} {{\n{timing}}}\n")
        args += ["--timing", "board.xumt"]
    return args


def inspect(chip, receipt, source, name, seed):
    report = json.loads((chip / "report.json").read_bytes())
    require(report == json.loads(receipt), "stdout differs from published report")
    expected = dict(schema=1, status="ok", implementation="native", board="not_run",
                    timing="not_verified", independent_readback="not_run", seed=seed,
                    **json.loads((source / "pins.json").read_bytes()))
    for key, value in expected.items():
        require(report[key] == value, (key, report[key], value))
    for filename in FILES:
        path = chip / filename
        require(path.is_file() and path.stat().st_size and not path.is_symlink(), path)
    require(report["image_bytes"] == (chip / "image.bit").stat().st_size, "image size")
    cells = json.loads((chip / "circuit.json").read_bytes())["cells"]
    actual = Counter(cell["kind"] for cell in cells)
    require(actual == report["resources"], (actual, report["resources"]))
    if name == LUT:
        require(actual == {"lut": 1, "input": 2, "output": 1}, actual)
        lut, = [cell for cell in cells if cell["kind"] == "lut"]
        repeats = 1 if expected["part"] == gm.PART else 4
        require(lut["params"] == [0, 1, 1, 0] * repeats, lut)
    return report


def compare(expected, actual, report):
    for name in FILES:
        left, right = (folder.joinpath(name).read_bytes() for folder in (expected, actual))
        if left != right:
            offset = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b),
                          min(len(left), len(right)))
            raise ValueError(f"{name} differs at byte {offset}: {left[offset:offset+8]!r} "
                             f"vs {right[offset:offset+8]!r}")
    reference = json.loads((expected / "report.json").read_bytes())
    for key in ("revision", "data_sha256", "constraints", "resources", "switches", "timing_analysis"):
        require(reference[key] == report[key], f"report differs: {key}")

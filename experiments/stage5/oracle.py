"""Stage 5 expects fixed public ports and stimuli, independent of the compiler."""

import csv
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from ..syntax import cases_blink, cases_comb, cases_flow, check, measure_backends
from ..syntax.verify_rtl import ROOT, check_language, testbench

MANIFEST = ROOT / "docs/stage-5-cases.csv"
PARAMS = ("CLK_HZ", "BLINK_HZ", "W")
# Pin the ec98dc97bd38 inputs and outputs, including sample order and pre-edge values.
VECTOR_SHA256 = "320380abbfdd0a712dbe90555fbd9ecb1d59be0dc0c0fd6b87821066026dfe86"


@dataclass(frozen=True)
class Case:
    source: Path
    top: str
    params: dict[str, int]
    vectors: tuple


def _references():
    expected = {}
    for group in (cases_comb, cases_blink, cases_flow):
        for name, params, vectors in group.cases():
            if name in ("adder", "blink", "fifo2"):
                key = name, tuple(sorted(params.items()))
                if key in expected:
                    raise ValueError(f"duplicate reference {key}")
                expected[key] = tuple(vectors)
    expected["adder", (("W", 65),)] = tuple(measure_backends.vectors("Adder"))
    data = json.dumps(sorted(expected.items()), sort_keys=True, separators=(",", ":"))
    if sha256(data.encode()).hexdigest() != VECTOR_SHA256:
        raise ValueError("stage 5 reference vectors changed")
    return expected


def load_cases(path=MANIFEST) -> tuple[Case, ...]:
    """Match the manifest against the independent reference by full configuration."""
    remaining = _references()
    result = []
    with Path(path).open(newline="", encoding="utf-8") as stream:
        rows = csv.reader(stream)
        header = ["source", "top", *PARAMS, "vectors"]
        if next(rows, None) != header:
            raise ValueError(f"{path}: expected {header}")
        for line, row in enumerate(rows, start=2):
            if len(row) != len(header):
                raise ValueError(f"{path}:{line}: wrong field count")
            source, top, *values, count = row
            params = {k: int(v) for k, v in zip(PARAMS, values) if v}
            name = top.lower()
            vectors = remaining.pop((name, tuple(sorted(params.items()))), None)
            if (vectors is None or top != name.capitalize()
                    or source != f"examples/{name}/next.xdl" or not (ROOT / source).is_file()):
                raise ValueError(f"{path}:{line}: duplicate or invalid configuration {row}")
            if count != str(len(vectors)):
                raise ValueError(f"{path}:{line}: expected {len(vectors)} vectors, got {count}")
            result.append(Case(ROOT / source, top, params, vectors))
    if remaining:
        raise ValueError(f"{path}: missing configurations {list(remaining)}")
    return tuple(result)


def _interface(case):
    """Only this independently specified interface drives the testbench."""
    width = case.params.get("W", 8)
    circuit = case.source.parent.name
    if circuit == "adder":
        inputs = dict(a=width, b=width, cin=1)
        outputs = dict(sum_out=width, carry=1)
    elif circuit == "blink":
        inputs = dict(clk=1, rst=1)
        outputs = dict(led=1)
    elif circuit == "fifo2":
        inputs = dict(clk=1, rst=1, valid_in=1, data_in=width, ready_out=1)
        outputs = dict(ready_in=1, valid_out=1, data_out=width)
    else:
        raise ValueError(f"unknown reference {case.source}")
    domains = {}
    if "clk" in inputs:
        domains["sync"] = SimpleNamespace(clock="clk", edge="rising", reset="rst",
                                          active_high=True, async_sync=False)
    return SimpleNamespace(name=case.top, inputs=inputs, outputs=outputs, domains=domains,
                           latch=None)


def validate(work: Path, case: Case, target: str, *, fault: bool = False) -> dict:
    """Exercise an existing dut.v or dut.sv. A mismatch propagates as ToolFailure."""
    design = _interface(case)
    check_language(work, target)
    check.simulate(work, design, case.vectors, target)
    if fault:
        return {}

    half = None
    if case.source.parent.name == "blink":
        half = case.params.get("CLK_HZ", 50_000_000) // (2 * case.params.get("BLINK_HZ", 1))
        # Observe the LED before each active edge as well. An asynchronously
        # cleared register can pass every post-edge sample of a synchronous test.
        bench = testbench(half).replace("Blink dut(", f"{case.top} dut(")
        (work / "tb.sv").write_text(bench)
        check.run_tb(work, target)

    cells, dffs = check.synthesize(work, case.top, target)
    if not cells or bool(dffs) != bool(design.domains):
        raise ValueError(f"{case.top}: unexpected cell counts {cells=} {dffs=}")

    # Verilog port padding/truncation can make a wrong-width design appear to pass.
    net = json.loads((work / "netlist.json").read_text())["modules"][case.top]
    actual = {n: (p["direction"], len(p["bits"])) for n, p in net["ports"].items()}
    expected = {n: ("input", w) for n, w in design.inputs.items()}
    expected.update({n: ("output", w) for n, w in design.outputs.items()})
    if actual != expected:
        raise ValueError(f"{case.top}: expected ports {expected}, got {actual}")
    if half is not None:
        width = max(1, (half - 1).bit_length())
        actual_width = len(net["netnames"].get("count", {}).get("bits", []))
        if actual_width != width:
            raise ValueError(f"{case.top}: expected {width}-bit count, got {actual_width}")
    return dict(cells=cells, dffs=dffs, seeded=half is not None and half > 9)

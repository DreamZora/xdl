"""Check enum decoding, actual source maps, two callers, and two semantic edits."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from xdl_tools.enums import generate, verify

from ..baselines.runner import FORMATS, check_fault, hardware, mapping
from ..rtl_map.audit import require
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage13.cases import Case
from ..stage13.hardware import logic
from .oracles import audio, decoder, queue

HERE = Path(__file__).parent


def run_sim(work, cmd, case, fault=None):
    path = work / "vectors.jsonl"
    path.write_text(vectors_text(case))
    proc = invoke(work, cmd, "--sim", path.name, "--batch-size", "7")
    if fault:
        check_fault(proc, cmd, case, fault)
    else:
        verify_trace(case, success(proc))
    return dict(samples=fault[0] if fault else len(case.vectors), vectors_sha256=digest(path))


def extremes(work, compiler):
    """Compile limits and exercise boundary encodings without enumerating a 64-bit code."""
    stats = {}
    for width, size in [(1, 1), (6, 64), (64, 2)]:
        maximum = (1 << width) - 1
        codes = list(range(size)) if width < 64 else [0, maximum]
        members = {f"V{i}": n for i, n in enumerate(codes)}
        spec = dict(version=1, module="EdgeDecode", width=width, result_width=width, members=members,
                    arms=[dict(when=[name], value=value) for name, value in members.items()],
                    invalid=dict(value=0))
        source, _ = generate(json.dumps(spec).encode())
        path = work / "EdgeDecode.xdl"
        path.write_bytes(source)
        probes = [0, 1, maximum - 1, maximum] if width == 64 else range(1 << width)
        rows = [(dict(code=n), dict(value=n if n in codes else 0, invalid=int(n not in codes)))
                for n in probes]
        case = Case("EdgeDecode", {}, dict(code=width), dict(value=width, invalid=1), rows)
        stats[str(width)] = run_sim(work, [compiler, path.name], case)
    return stats


def trace_hits(work, cmd, raw, source, trace):
    """Join the declaration map to four compiler maps using the actual source digest."""
    verify(raw, source, trace)
    spec, metadata = json.loads(raw), json.loads(trace)
    name = spec["module"]
    data = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
    unit = data["definitions"][name]
    require(data["sources"][unit["source"]] == metadata["xdl_sha256"], "wrong decoder")
    require(unit["source"] == name + ".xdl", "wrong filename")
    members = {}
    for label in spec["members"]:
        signal = unit["signals"]["hit_" + label]
        line = signal["source"]["line"]
        pointer = "/members/" + label
        require(metadata["lines"][str(line)] == [pointer], f"lost member {label}")
        members[pointer] = dict(xdl=line, **{fmt: signal[fmt]["line"] for fmt in FORMATS})
    muxes = {}
    for fmt, kind in (("rtlil", "$mux"), ("gates", "$_MUX_")):
        covered = set()
        for cell in unit["netlists"][fmt]["cells"].values():
            if cell["type"] != kind:
                continue
            line = cell["source"]["line"]
            pointer = metadata["lines"][str(line)][0]
            covered.add(pointer)
            muxes.setdefault(pointer, dict(xdl=line)).setdefault(fmt, []).append(cell["line"])
        require(covered == {f"/arms/{i}" for i in range(len(spec["arms"]))}, "lost branch")
    return dict(spec_sha256=metadata["spec_sha256"], map_sha256=sha256(trace).hexdigest(),
                members=members, arms=muxes)


def trial(work, compiler, case, name, variant, quick):
    top, sub = case.name + ".xdl", name + ".xdl"
    cmd = [compiler, top, "--lib", sub]
    (work / top).write_bytes((HERE / top).read_bytes())
    fault = None
    if variant == "explicit":
        source = (HERE / "ref" / sub).read_bytes()
    else:
        raw = (HERE / (name + ".json")).read_bytes()
        if variant == "fault":
            spec = json.loads(raw)
            if name == "AudioMode":
                spec["arms"][2]["value"] = 1
                fault = (2, "after", "sample_out", 255, 1)
            else:
                spec["invalid"]["as"] = "Flush"
                fault = (3, "after", "slots", 1, 0)
            raw = json.dumps(spec).encode()
        source, trace = generate(raw)
    (work / sub).write_bytes(source)
    result = run_sim(work, cmd, case, fault)
    if fault:
        result["first_difference"] = list(fault)
    else:
        result["decoder"] = run_sim(work, [compiler, sub], decoder(name))
    spec = SimpleNamespace(GRAPH={case.name: dict(decode=name), name: {}}, SOURCES=[top, sub])
    outputs = {fmt: success(invoke(work, cmd, "--emit", fmt)) for fmt in FORMATS}
    result["mapping"] = mapping(work, cmd, spec, outputs)
    require(result["mapping"]["state_bits"] == case.state_bits, "unexpected register count")
    if variant != "explicit":
        result["trace"] = trace_hits(work, cmd, raw, source, trace)
    if not quick:
        report = {}
        for fmt, text in outputs.items():
            raw_result = hardware(work, spec, case, fmt, text, fault, case.state_bits)
            module = json.loads((work / "mapped.json").read_text())["modules"][case.name]
            cost = logic(module)
            require(cost["flops"] == case.state_bits, "unexpected mapped state")
            report[fmt] = dict(sha256=raw_result["sha256"], **cost)
        result["hardware"] = report
    return result


def measure(compiler, quick):
    report = dict(compiler_sha256=digest(compiler))
    if not quick:
        report.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    with TemporaryDirectory() as tmp:
        report["limits"] = extremes(Path(tmp), compiler)
    for case, decoder_name in ((audio(), "AudioMode"), (queue(), "QueueOp")):
        callers = {}
        for variant in ("explicit", "generated", "fault"):
            with TemporaryDirectory() as tmp:
                callers[variant] = trial(Path(tmp), compiler, case, decoder_name, variant, quick)
        report[case.name] = callers
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/p43/default/release/xdl"))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--quick", action="store_true", help="skip synthesis and hardware replay")
    mode.add_argument("--compare", action="store_true", help="rerun and compare the full archive")
    args = cli.parse_args()
    result = measure(args.compiler.resolve(), args.quick)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.compare:
        require(text == (HERE / "results.json").read_text(), "archive differs")
        print("47c: full replay and archive match")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()

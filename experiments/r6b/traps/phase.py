"""Locate every mapped Q pin and isolate the effect of the Yosys FSM pass."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines import runner
from ...example_history import ROOT as ARCHIVE
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest, version
from ...syntax.verify_rtl import run, write_dut, yosys_read
from . import INPUTS, OUTPUTS, plan
from .check import GRAPH, SOURCES, TOP, VECTORS

HERE = Path(__file__).parent
SPEC = SimpleNamespace(SOURCES=[str(Path(p).with_suffix(".xdl")) for p in SOURCES], GRAPH=GRAPH, INPUTS=INPUTS, OUTPUTS=OUTPUTS)


def registers(ir):
    """Name registers from Xumi roles, before synthesis aliases appear."""
    result = {}
    for path, unit in [("", TOP), *GRAPH[TOP].items()]:
        signals = ir["definitions"][unit]["signals"]
        result[path] = {k: v["width"] for k, v in signals.items() if v["role"] == "register"}
    return result


def pins(module, widths):
    """Every FF output must have exactly one architectural or internal state name."""
    q = {}
    for cell in module["cells"].values():
        if "DFF" in cell["type"].upper():
            for b in cell["connections"]["Q"]:
                if not isinstance(b, int) or b in q:
                    raise ValueError(f"ambiguous Q pin {b}")
                q[b] = cell["type"]
    named, missing = {}, {}
    for label, width in widths.items():
        wire = module["netnames"][label]
        bits = wire["bits"]
        if wire.get("offset", 0) or wire.get("upto", 0):
            raise ValueError(f"unsupported net index {label}")
        for i, bit in enumerate(bits):
            if bit == "0":
                continue
            if bit not in q or bit in named:
                raise ValueError(f"{label}[{i}] has no unique Q driver")
            named[bit] = f"{label}[{i}]"
        # The bit-level flow may physically narrow a named wire after trimming.
        if label != "phase":
            omitted = [i for i in range(width) if i >= len(bits) or bits[i] == "0"]
            if omitted:
                missing[label] = omitted
            if len(bits) > width:
                raise ValueError(f"unexpected width increase for {label}")
    if q.keys() != named.keys():
        raise ValueError("unattributed FF outputs")
    return q, named, missing


def mapped(module, widths, log, path):
    q, named, omitted = pins(module, widths)
    phase = module["netnames"]["phase"]
    lanes = phase["bits"]
    onehot = bool(int(phase["attributes"].get("onehot", "0"), 2))
    recode = dict(re.findall(r"^  ([01]{3}) -> ([-1]{7})$", log, re.M))
    if onehot:
        if ("Found FSM state register PipeCore32.phase." not in log
                or "mapping auto encoding to `one-hot`" not in log
                or set(recode) != {f"{i:03b}" for i in range(7)}
                or set(recode.values()) != {"-"*i+"1"+"-"*(6-i) for i in range(7)}):
            raise ValueError("incomplete phase recoding evidence")
    elif recode:
        raise ValueError("unexpected FSM recoding")
    other = sorted(name for name in named.values() if not name.startswith("phase["))
    return dict(cells=len(module["cells"]), flops=len(q), phase_bits=len(lanes),
                onehot=onehot, recode=recode, phase_q=[dict(id=b, cell=q[b]) for b in lanes],
                other_bits=len(other), omitted=omitted,
                other_sha256=sha256("\n".join(other).encode()).hexdigest(),
                mapped_sha256=digest(path)), other


def replay(work, code, target, variant, labels, case):
    if target in runner.DIRECT:
        (work / "dut.il").write_text(code)
        read = "read_rtlil dut.il"
    else:
        write_dut(work, code, target)
        read = yosys_read(target) + "; proc"
    extra = " -nofsm" if variant == "control" else ""
    if variant == "unmap_reset":
        read += "; dffunmap -srst-only"
    # Keep baselines.runner.hardware's pass order and dumps. Leave logging on.
    log = run(work, "yosys", "-p",
              f"{read}; hierarchy -check -top {TOP}; check -assert; write_json raw.json; "
              "write_verilog -noattr raw.v; "
              f"synth -top {TOP} -flatten -noabc{extra}; check -assert; scc -expect 0; "
              "write_json mapped.json; write_verilog -noattr mapped.v", timeout=120)
    raw = json.loads((work / "raw.json").read_text())["modules"]
    runner.check_hierarchy(raw, GRAPH, netlist=True)
    widths, raw_bits = {}, 0
    for prefix, fields in labels.items():
        unit = raw[GRAPH[TOP][prefix] if prefix else TOP]
        q, named, missing = pins(unit, fields)
        if missing or len(named) != sum(fields.values()):
            raise ValueError(f"unexpected raw Q pins: {prefix}")
        raw_bits += len(q)
        widths.update({(prefix+"." if prefix else "")+k: n for k, n in fields.items()})
    raw_q, _, _ = pins(raw[TOP], labels[""])
    phase = raw[TOP]["netnames"]["phase"]["bits"]
    design = json.loads((work / "mapped.json").read_text())["modules"][TOP]
    result, other = mapped(design, widths, log, work / "mapped.json")
    result.update(raw_bits=raw_bits, raw_phase=[raw_q[b] for b in phase])
    # Re-exercise the mapped design under the complete pinned local trace.
    write_dut(work, (work / "mapped.v").read_text(), "v")
    runner.replay_hw(work, case, "v", None)
    return result, other


def compare(target, binary, archive, case):
    with TemporaryDirectory(prefix="xumi-r6b-phase-") as tmp:
        work = Path(tmp)
        command = runner.project(work, binary, SPEC, source_root=ARCHIVE)
        for name, checksum in archive["mapping"]["sources"].items():
            if digest(work/name) != checksum:
                raise ValueError(f"changed source: {name}")
        code = success(invoke(work, command, "--emit", target))
        previous = archive["hardware"][target]
        checksum = sha256(code.encode()).hexdigest()
        if checksum != previous["sha256"]:
            raise ValueError(f"{target} is not the replayed artifact")
        labels = registers(json.loads(success(invoke(work, command, "--emit", "ir"))))
        output = dict(sha256=checksum)
        variants = ["original", "control"]
        if target in runner.DIRECT:
            variants.append("unmap_reset")
        normal = None
        for name in variants:
            record, other = replay(work, code, target, name, labels, case)
            expected = (target in ("v", "sv") and name == "original"
                        or target == "rtlil" and name == "unmap_reset")
            if (record["onehot"] != expected or record["phase_bits"] != (7 if expected else 3)
                    or record["raw_bits"] != 1383 or len(record["raw_phase"]) != 3
                    or record["other_bits"] != 1319):
                raise ValueError(f"{target} {name} unexpected FF inventory")
            if name == "original" and any(record[k] != previous[k] for k in ("cells", "flops")):
                raise ValueError(f"failed to reproduce {target} synthesis")
            if normal is not None and other != normal:
                raise ValueError(f"{target} non-phase registers changed")
            normal = other
            output[name] = record
        return output, normal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    archive = json.loads((HERE/"results.json").read_text())
    case = runner.interface(SPEC, plan().rows)
    vectors = sha256(runner.vectors_text(case).encode()).hexdigest()
    if archive["vectors_sha256"] != vectors or vectors != VECTORS:
        raise ValueError("trace changed")
    result = dict(yosys=version("yosys", "-V"), compiler=digest(binary),
                  samples=len(case.vectors), vectors_sha256=vectors)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {t: pool.submit(compare, t, binary, archive, case) for t in runner.FORMATS}
        common = None
        for target, job in jobs.items():
            output, labels = job.result()
            if common is not None and labels != common:
                raise ValueError(f"{target} differs outside phase")
            common = labels
            result[target] = output
            print(target, "FFs", output["original"]["flops"], "with -nofsm",
                  output["control"]["flops"], "other bits", len(labels))
    if digest(binary) != result["compiler"]:
        raise ValueError("changed compiler")
    if args.json:
        if args.json.resolve() in (binary, HERE/"results.json"):
            parser.error("choose a separate output")
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()

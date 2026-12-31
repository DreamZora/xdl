"""Exercise the actual comparison, then replay its exact two SV and Yosys outputs."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage7d.engine_errors import observations
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import simulate

from . import compare, run
from .oracle import addresses, axes, memory

HERE = Path(__file__).resolve().parent


def replay(work, command, case):
    top, inputs, outputs, rows = case
    stimulus = work / "inputs.jsonl"
    stimulus.write_text("".join(json.dumps(r) + "\n" for r in rows))
    trace = list(map(json.loads, run(*command, "--sim", stimulus).stdout.splitlines()))
    n = len(rows)
    require(trace.pop() == dict(engine="interpreter", checked=n, samples=n, status="ok"), top)
    require(trace == observations(rows), f"{top}: interpreter mismatch")
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs))+"\n" for r in rows))
    want = [pack(r[phase], outputs) for r in rows for phase in ("before", "expect") if phase in r]
    for source in ("dut.sv", "mapped.v"):
        got = simulate(work, source, top)
        for i, (line, pins) in enumerate(zip(got, want, strict=True)):
            require(line.split() == pins, (top, source, i, line, pins))
    return dict(samples=n, observations=len(want))


def first_difference(before, after):
    for sample, (row, new) in enumerate(zip(before, after, strict=True), 1):
        require(row["inputs"] == new["inputs"], "stimulus changed")
        for phase in ("before", "expect"):
            for name, value in row.get(phase, {}).items():
                other = new[phase][name]
                if value != other:
                    return dict(sample=sample, phase="before" if phase == "before" else "after",
                                signal=name, old=value, new=other)


def exercise(compiler, directory, revision, cases):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        folder = HERE / directory
        old = folder / "old.xum"
        new = folder / revision
        deps = ["--lib", folder / "sample_word.xum"] if directory == "axis" else []
        report = compare(work, compiler, old, new, deps)
        structure, measured = report["structure"], report["synthesis"]
        require(structure["changed"], (directory, revision))
        diff = first_difference(cases[0][-1], cases[1][-1])
        counts = {}
        for side, path, case in zip(("old", "new"), (old, new), cases, strict=True):
            require(measured[side]["top"] == structure[side]["top"] == case[0], side)
            require(not measured[side]["warnings"], measured[side]["warnings"])
            pins = replay(work / side, [compiler, path, *deps], case)
            counts[side] = dict(**pins, **measured[side]["metrics"],
                                logic_ops=structure[side]["metrics"]["logic_ops"],
                                comb_depth=structure[side]["metrics"]["comb_depth"])
        if directory == "axis":
            require([w["kind"] for w in structure["warnings"]] == ["latency"], structure["warnings"])
            require(all(structure[s]["metrics"]["instances"] == 2 for s in counts), structure)
            require([counts[s]["flop_bits"] for s in counts] == [17, 25], counts)
            require([structure[s]["metrics"]["register_bits"] for s in counts] == [17, 25], counts)
            for pin, timing in {"pan_cmd": [1, 2], "tilt_cmd": [1, 1], "execute": [1, 1]}.items():
                require([structure[s]["outputs"][pin]["latency"] for s in counts] == timing, pin)
            require(diff == dict(sample=2, phase="after", signal="pan_cmd", old=37, new=0), diff)
        else:
            require(not any(measured["delta"].values()), measured["delta"])
            if revision == "new.xum":
                require(diff == dict(sample=17, phase="after", signal="address", old=1, new=0), diff)
            else:
                require(diff is None and counts["old"]["logic_ops"] < counts["new"]["logic_ops"],
                        (diff, counts))
        return dict(**counts, first_difference=diff, synthesis_delta=measured["delta"],
                    warnings=[w["kind"] for w in structure["warnings"]])


def controls(compiler):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = HERE / "axis/old.xum"
        deps = ["--lib", HERE / "axis/sample_word.xum"]
        same = work / "moved.xum"
        same.write_text("// Same logic in a new file.\n" + path.read_text())
        moved = compare(work, compiler, path, same, deps)
        require(not moved["structure"]["changed"] and not any(moved["synthesis"]["delta"].values()),
                "file relocation changed the comparison")
        return dict(yosys=moved["synthesis"]["yosys"], command=moved["synthesis"]["command"],
                    relocation_changed=moved["structure"]["changed"])


def storage(compiler):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = HERE.parents[2] / "examples/storage/ram.xum"
        report = compare(work, compiler, path, path, ["--old", "-P", "D=3", "--new", "-P", "D=5"])
        summaries = {}
        for side, depth in (("old", 3), ("new", 5)):
            bits = report["structure"][side]["metrics"]["ram_bits"]
            measured = report["synthesis"][side]["metrics"]
            require(bits == depth*8 and measured["flop_bits"] == bits+8, side)
            pins = replay(work / side, [compiler, path, "-P", f"D={depth}"], memory(depth))
            summaries[side] = dict(**pins, **measured, ram_bits=bits)
        return dict(**summaries, synthesis_delta=report["synthesis"]["delta"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    xumi = parser.parse_args().compiler.resolve(strict=True)
    results = dict(controls=controls(xumi), storage=storage(xumi),
                   axis=exercise(xumi, "axis", "new.xum", [axes(8, False), axes(8, True)]),
                   swap=exercise(xumi, "address", "new.xum", [addresses(False), addresses(True)]),
                   neutral=exercise(xumi, "address", "equivalent.xum", [addresses(False)] * 2))
    print(json.dumps(results, indent=2, sort_keys=True))

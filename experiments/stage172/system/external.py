"""Only hand the external tools designs, consumer sources and independent vectors."""
from shutil import copyfile

from experiments.stage78lang.replay import bench, compare, require, word
from experiments.stage170.downstream import run, synthesize
from .vectors import HERE, vectors
from .oracle import INPUTS, OUTPUTS, STATION, suite


def sampler(work, rtl, fmt, config, variant):
    work.mkdir()
    design = "sampler." + fmt
    (work / design).write_text(rtl)
    rows = suite(config, original=variant == "original")
    (work / "bench.v").write_text(bench(INPUTS, OUTPUTS, "sampler", len(rows)))
    (work / "rows.txt").write_text("".join(
        "".join(word(p[k], w) for k, w in INPUTS.items()) + "\n" for _, p, _ in rows))
    expected = [(p, {k: word(v, OUTPUTS[k]) for k, v in (want or {}).items()})
                for _, p, want in rows]
    cost = synthesize(work, design, fmt, "sampler", INPUTS, OUTPUTS)
    require(cost["flops"] <= 104 and cost["combinational"] <= 240 and cost["depth"] <= 24,
            (variant, fmt, cost))
    for source in (design if fmt in ("sv", "v") else "before.v", "mapped.v"):
        lang = "-g2012" if source.endswith(".sv") else "-g2005"
        run(work, "iverilog", lang, "-s", "sampler", "-tnull", source)
        run(work, "iverilog", lang, "-s", "bench", "-o", "sim", source, "bench.v")
        trace = [dict(zip(OUTPUTS, line.split(), strict=True))
                 for line in run(work, "vvp", "sim").splitlines()]
        fault = compare(expected, trace)
        if variant == "swapped":
            require(set(fault) == {"payload"} and fault["payload"]["first"] == 34
                    and int(fault["payload"]["observed"], 2) == 201, fault)
        else:
            require(not fault, (variant, fmt, source, fault))
    return cost


def station(work, config, variant, rtl, digest, parametric):
    work.mkdir()
    flags = ["BLUE"] if config == "blue" else []
    if parametric:
        flags.append("PARAMETRIC")
    (work / "mode.sv").write_text("".join(f"`define {flag}\n" for flag in flags))
    (work / "sampler.sv").write_text(rtl)
    (work / "design.sv").write_text(digest)
    for file in ("station.sv", "receiver/receiver.sv", "station_tb.sv"):
        copyfile(HERE / file, work / (HERE / file).name)
    path, expected = vectors(config, variant == "original")
    require(path.read_text() == expected, ("stale vectors", path))
    copyfile(path, work / "events.vec")
    sources = "mode.sv sampler.sv design.sv receiver.sv station.sv"
    cost = synthesize(work, sources, "sv", "station", INPUTS, STATION)
    require(cost["flops"] <= 121 and cost["combinational"] <= 310 and cost["depth"] <= 32,
            (config, variant, cost))
    for design in (sources, "mapped.v"):
        run(work, "iverilog", "-g2012", "-s", "station", "-tnull", *design.split())
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", *design.split(), "station_tb.sv")
        bad = variant == "swapped"
        log = run(work, "vvp", "sim", "+vectors=events.vec", fail=bad)
        if bad:
            require("event=34 t=16 after" in log, log)
        else:
            require(log.strip() == f"PASS {2*int(expected.splitlines()[0])-1}", log)
    return cost

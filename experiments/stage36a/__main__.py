"""Route initialized RAM, audit actual configuration bits and replay external pins."""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import re
import shutil
import subprocess

from xumi_tools.project import build, ProjectError
from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest, run
from . import audit, oracle
from .oracle import require


HERE = Path(__file__).resolve().parent
RAM = "SB_RAM40_4K"
BITSTREAMS = ("old", "flip", "bypass")
SYNTH = ("read_verilog -sv ram.sv; synth_ice40 -top Ram -device hx -json mapped.json; "
         "check -assert; write_verilog -noattr mapped.v")


def project(work, compiler, case):
    flip = case == "flip"
    new = case in ("new", "bypass")
    for name in ("Ram.xum", "data.hex", "xumi.toml", "xumi.lock", "pins.pcf"):
        shutil.copyfile(HERE/name, work/name)
    source, image, manifest = (work/k for k in ("Ram.xum", "data.hex", "xumi.toml"))
    require(image.read_text().splitlines() == [f"{w:04x}" for w in oracle.image()], "stale fixture")
    if case == "new":
        source.write_text(source.read_text().replace("read_old", "read_new"))
    if case == "bypass":
        shutil.copyfile(HERE/"bypass/Ram.xum", source)
    lock_status = "locked"
    if flip:
        image.write_text("".join(f"{w:04x}\n" for w in oracle.image(True)))
        try:
            build(manifest, compiler, locked=True)
        except ProjectError as error:
            require(error.code == "E_LOCK" and error.context["changed"] == ["images", "DATA", "sha256"],
                    f"unexpected lock error {error}")
            lock_status = "E_LOCK, repinned in copy"
        else:
            raise ValueError("bit change did not invalidate lock")
        build(manifest, compiler, write_lock=True)
    compiled = build(manifest, compiler, locked=True)
    cmd = (compiler, "Ram.xum", "--image", "DATA=data.hex")
    (work/"ram.sv").write_text(compiled.artifacts["sv"])
    run(work, *cmd, "--emit", "netmap", "-o", "map.json")
    verify = json.loads(run(work, *cmd, "--verify-map", "map.json", "--verify-sv", "ram.sv"))
    meta = json.loads((work/"map.json").read_bytes())
    info = meta["definitions"]["Ram"]["memories"]["cells"]
    require(verify["ok"] and verify["verified"] == ["map", "sv"] and
            meta["images"] == {"DATA": digest(image)} and
            (info["image"], info["width"], info["depth"], info["read"]["mode"]) ==
            ("DATA", 16, 256, "read_new" if case == "new" else "read_old"),
            "locked project and map mismatch")
    # Check all observations from actual input levels. Compare every location,
    # even after the first divergence of a mutated test.
    counts = oracle.prepare(work, new)
    stimuli = [json.loads(s) for s in (work/"checks.jsonl").read_text().splitlines()]
    (work/"inputs.jsonl").write_text("".join(json.dumps(dict(inputs=r["inputs"]))+"\n"
                                            for r in stimuli))
    raw = run(work, *cmd, "--sim", "inputs.jsonl").splitlines()
    require(json.loads(raw.pop()) == dict(engine="interpreter", checked=0,
                                          samples=counts["cycles"], status="ok"), "short simulation")
    for sample, (row, (_, _, before, after)) in enumerate(zip(raw, oracle.samples(new, flip),
                                                           strict=True), 1):
        require(json.loads(row) == dict(before=None if before is None else dict(q=before),
                                         after=dict(q=after), sample=sample), f"interpreter {sample}")
    checked = subprocess.run([*cmd, "--sim", "checks.jsonl"], cwd=work, capture_output=True,
                             text=True, timeout=60)
    if flip:
        require(checked.returncode == 1 and "E_MISMATCH: sample 175 phase=after signal=q" in checked.stderr
                and "expected=17852 actual=19900" in checked.stderr, checked.stderr)
    else:
        require(checked.returncode == 0 and json.loads(checked.stdout.splitlines()[-1])["checked"]
                == counts["cycles"], checked.stderr)
    return dict(lock=lock_status, **counts, source_sha256={name: digest(work/name) for name in
                ("Ram.xum", "data.hex", "xumi.lock", "xumi.toml", "ram.sv", "pins.pcf", "checks.jsonl")})


def simulate(work, label, model, counts, case):
    new, flip = case in ("new", "bypass"), case == "flip"
    library = [] if label == "rtl" else [model]
    flags = ["-DSOCKET"] if label == "chip" else []
    design = ("ram.sv" if (work/"ram.sv").exists() else "ram.v") if label == "rtl" else label+".v"
    program = label+".vvp"
    run(work, "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", *flags, "-s", "tb",
        "-o", program, design, *library, "bench.sv", log=label+".warnings")
    warnings = (work/(label+".warnings")).read_text()
    if label == "routed":
        require(re.fullmatch(r"bench.sv:\d+: warning: output port q is coerced to inout.\n", warnings),
                f"unexpected routed IO diagnostics {warnings[:500]}")
    else:
        require(not warnings, warnings[:500])
    require(audit.elaborated(work/program) == counts, f"wrong {label} Icarus cell count")
    trace = run(work, "vvp", program)
    log = work/(label+".log")
    log.write_text(trace)
    result = oracle.check(trace, new, flip)
    if flip:
        require(result["first"] == dict(step=175, phase="S", group="initial", expected=0x45bc,
                                        actual=0x4dbc, xor=0x0800), "wrong flipped image first error")
    return dict(**result, sha256=digest(log))


def decode(work, model, case):
    run(work, "iceunpack", "ram.bin", "decoded.asc")
    run(work, "icepack", "decoded.asc", "again.bin")
    require((work/"ram.bin").stat().st_size == 32220 and
            (work/"ram.bin").read_bytes() == (work/"again.bin").read_bytes(), "bitstream round trip")
    chip = run(work, "icebox_vlog", "-D", "-d", "tq144", "-l", "-n", "Chip", "decoded.asc")
    (work/"chip.v").write_text(chip)
    site = audit.decoded(chip, (work/"decoded.asc").read_text(), case == "flip")
    trace = simulate(work, "chip", model, {RAM: 1}, case)
    files = ("bench.sv", "stimulus.txt", "ram.bin", "decoded.asc", "chip.v")
    return dict(trace=trace, site=site, sha256={name: digest(work/name) for name in files})


def measure(work, compiler, base, model, case):
    work.mkdir()
    shutil.copyfile(HERE/"bench.sv", work/"bench.sv")
    result = project(work, compiler, case)
    result.update(_implement(work, base, model, case, SYNTH))
    log = (work/"synth.log").read_text()
    evidence = [line for line in log.splitlines()
                if ("Checking read port" in line and "in module" in line)
                or "mapping memory Ram.cells via" in line or "using FF mapping for memory Ram.cells" in line]
    require(evidence, "missing RAM pass log")
    result["inference"] = evidence
    if case in BITSTREAMS:
        data = gzip.compress((work/"ram.bin").read_bytes(), mtime=0)
        (work.parent/f"{case}.bin.gz").write_bytes(data)
    return result


def hardware(work: Path, source: Path, base: list, model: Path, *, new=True) -> dict:
    """Exercise a standalone generated Ram RTL, with the same physical socket and input schedule."""
    require(source.suffix in (".sv", ".v"), "expected Verilog or SystemVerilog")
    work.mkdir()
    for name in ("bench.sv", "pins.pcf"):
        shutil.copyfile(HERE/name, work/name)
    shutil.copyfile(source, work/("ram"+source.suffix))
    result = oracle.prepare(work, new)
    synth = SYNTH if source.suffix == ".sv" else SYNTH.replace("-sv ram.sv", "ram.v")
    result.update(_implement(work, base, model, "bypass" if new else "old", synth))
    return result


def _implement(work, base, model, case, synth):
    result = {}
    (work/"synth.log").write_text(run(work, "yosys", "-p", synth, log="yosys.err"))
    mapped = json.loads((work/"mapped.json").read_bytes())["modules"]["Ram"]
    counts = dict(Counter(c["type"] for c in mapped["cells"].values()))
    result["mapped"] = counts
    result["rtl"] = simulate(work, "rtl", model, {}, case)
    result["mapped_sim"] = simulate(work, "mapped", model, counts, case)
    require(result["rtl"] == result["mapped_sim"], "RTL and synthesis disagree")
    command = [*base, "--pcf", "pins.pcf", "--json", "mapped.json", "--seed", "41",
               "--placer", "heap", "--router", "router1", "--freq", "25", "--report", "timing.json",
               "--write", "routed.json", "--asc", "pins.asc"]
    if case == "new":
        require(counts == {"SB_DFFE": 4096, "SB_DFFESR": 16, "SB_LUT4": 8032},
                "read_new mapping changed, review the control")
        run(work, *command, log="route.log", status=255)
        log = (work/"route.log").read_text()
        require("no BELs remaining to implement cell type 'ICESTORM_LC'" in log
                and re.search(r"ICESTORM_LC:\s+12130/\s+1280", log) and not (work/"pins.asc").exists(),
                "expected the original placement failure")
        result["placement"] = dict(status="failed", needed_LC=12130, available_LC=1280)
        return result
    run(work, *command, log="route.log")
    run(work, "icepack", "pins.asc", "ram.bin")
    result["decoded"] = decode(work, model, case)
    result.update(audit.implementation(work, mapped, (work/"chip.v").read_text(),
                                       result["decoded"]["site"], case == "flip"))
    run(work, "yosys", "-qp", "read_json routed.json; rename top Ram; write_verilog -noattr routed.v")
    result["routed_sim"] = simulate(work, "routed", model, result["routed"] | {RAM: 1}, case)
    require(result["rtl"] == result["routed_sim"] == result["decoded"]["trace"],
            "deployed logic changed samples")
    return result


def replay(out, model):
    archive = json.loads((HERE/"results.json").read_bytes())
    require(digest(model) == archive["tools"]["sha256"]["cells_sim"], "different simulation models")
    for case in BITSTREAMS:
        work = out/case
        work.mkdir()
        shutil.copyfile(HERE/"bench.sv", work/"bench.sv")
        oracle.prepare(work, case == "bypass")
        (work/"ram.bin").write_bytes(gzip.decompress((HERE/f"{case}.bin.gz").read_bytes()))
        expected = archive["cases"][case]["decoded"]
        require(digest(work/"ram.bin") == expected["sha256"]["ram.bin"], "stale bitstream")
        actual = decode(work, model, case)
        require(actual == expected, f"different replay of {case}")
        print(case, actual["trace"])
    require(audit.image_difference(out) == archive["physical_change"], "wrong physical bit")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--compiler", type=Path)
    mode.add_argument("--replay", type=Path, metavar="CELLS_SIM", help="supply the original ice40/cells_sim.v")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), "expected empty output directory")
    if args.replay:
        replay(out, args.replay.resolve(strict=True))
        return
    compiler = args.compiler.resolve(strict=True)
    base, model, versions = tools(out, resolve(MANIFEST))
    versions["sha256"].update(compiler=digest(compiler), cells_sim=digest(model))
    cases = {}
    for case in (*BITSTREAMS, "new"):
        cases[case] = measure(out/case, compiler, base, model, case)
        print(case, cases[case]["mapped"], cases[case]["rtl"], flush=True)
    require(cases["new"]["rtl"] == cases["bypass"]["rtl"], "read_new and bypass disagree")
    require(len({cases[k]["decoded"]["sha256"]["ram.bin"] for k in BITSTREAMS}) == 3,
            "different experiments reused one bitstream")
    result = dict(tools=versions, seed=41, synth=SYNTH, cases=cases,
                  physical_change=audit.image_difference(out))
    require(digest(compiler) == versions["sha256"]["compiler"] and
            digest(model) == versions["sha256"]["cells_sim"], "executable or model changed")
    (out/"results.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()

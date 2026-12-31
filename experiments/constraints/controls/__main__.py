"""Run the positive control, one-factor changes and deliberate blind spots."""
import argparse
import json
from pathlib import Path
import shutil
import tempfile

from experiments.evidence_output import new_report, save_report
from ...sta_probe.ihp.check import CASES
from .build import FORMATS, HERE, ROOT, SOURCE, compile_design, digest, map_design, run
from .sta import ALL, BITS, GATE, PULSES, RESET, check_model, constraints, parse, script

SCENES = ("base", "release", "gate", "short_high", "short_low", "cut", "native", "default", "override")
SKIPPED = {"native": PULSES, "cut": {k for k in RESET if k.startswith(BITS[0])},
           "default": {"enable:low", "enable:high"}}


def validate(scene, values, base):
    missing = ALL - values.keys()
    if missing != SKIPPED.get(scene, set()) or values.keys() - ALL:
        raise ValueError(f"E_CTRL_COVERAGE: {scene} missing {sorted(missing)} extra {sorted(values.keys()-ALL)}")
    expected = {"release": RESET, "cut": RESET - missing, "gate": GATE,
                "short_high": {k for k in PULSES if k.endswith("high")},
                "short_low": {k for k in PULSES if k.endswith("low")}}.get(scene, set())
    failed = {k for k, v in values.items() if v < 0}
    if failed != expected:
        raise ValueError(f"E_CTRL_STATUS: {scene} unexpected sign at {sorted(failed ^ expected)}")
    # Compare every unchanged obligation too. A new tool honoring the override
    # would deliberately fail here, requiring review of that negative case.
    for key, value in sorted(values.items()):
        delta = 0
        if key in PULSES and scene in ("short_high", "short_low"):
            delta = -4.75 if key in expected else 4.75
        elif key in expected:
            delta = -3 if key.endswith(("removal", "hold")) else -8
        if abs(value - base[key] - delta) > 0.000005:
            raise ValueError(f"E_CTRL_DELTA: {scene} {key}, expected {delta}, observed {value-base[key]} ns")
    summary = {"observed": len(values), "violations": sorted(failed)}
    if missing:
        code = "E_CTRL_UNVERIFIED" if scene == "native" else "E_CTRL_COVERAGE"
        summary[code] = sorted(missing)
    if scene == "override":
        summary["E_CTRL_INEFFECTIVE"] = sorted(GATE)
    return summary


def libraries(folder):
    result = {}
    for name, sha, *_ in CASES:
        path = folder / f"sg13g2_stdcell_{name}.lib"
        if not path.is_file() or digest(path) != sha:
            raise ValueError(f"E_CTRL_MODEL: missing or changed Liberty {path}")
        liberty = path.read_text()
        check_model(liberty)
        damaged = liberty.replace("timing_type : removal_rising;", "")
        try:
            check_model(damaged)
        except ValueError as exc:
            if "RESET_B removal_rising" not in str(exc):
                raise
        else:
            raise ValueError("accepted a missing removal arc")
        result[name] = path
    return result


def observe(folder, mapping, timing, libs):
    corners = {}
    inputs = {}
    scenes = {}
    for scene in SCENES:
        board = timing.get(scene, timing["base"])
        sdc, tcl = (folder/f"{scene}.{suffix}" for suffix in ("sdc", "tcl"))
        sdc.write_text(constraints(board, mapping, scene))
        tcl.write_text(script(mapping, scene))
        inputs[scene] = dict(sdc=digest(sdc), tcl=digest(tcl))
    for name, path in libs.items():
        shutil.copyfile(path, folder/"corner.lib")
        slacks, logs = {}, {}
        for scene in SCENES:
            log = folder/f"{name}.{scene}.log"
            log.write_text(run(folder, "sta", "-no_init", "-no_splash", "-exit", f"{scene}.tcl"))
            logs[scene] = digest(log)
            try:
                values = parse(log.read_text(), mapping, scene)
                if scene == "base":
                    base = values
                summary = validate(scene, values, base)
            except ValueError as exc:
                raise ValueError(f"{exc} in {log}") from exc
            if scenes.setdefault(scene, summary) != summary:
                raise ValueError(f"E_CTRL_STATUS: {scene} disagrees in {name}")
            slacks[scene] = {k: v for k, v in values.items() if scene == "base" or v != base[k]}
        corners[name] = dict(liberty=digest(path), reports=logs, slack_ns=slacks)
    return dict(inputs=inputs, corners=corners, checks=scenes)


def measure(work, compiler, libs):
    versions = dict(sta=run(work, "sta", "-version").strip(),
                    yosys=run(work, "yosys", "-V").strip(),
                    iverilog=run(work, "iverilog", "-V").splitlines()[0].strip())
    (work/"compiler.sha256").write_text(digest(compiler)+"\n")
    timing, sources = compile_design(work, compiler)
    paths = {}
    for fmt in FORMATS:
        mapping, maps = map_design(work, fmt, libs["typ_1p20V_25C"])
        paths[fmt] = dict(source=digest(work/f"design.{fmt}"), mapping=mapping, **maps)
        result = observe(work/fmt, mapping, timing, libs)
        if fmt == "v":
            reference = result
        elif result != reference:
            raise ValueError("E_CTRL_DIFFERENCE: Verilog and RTLIL differ in reports or constraints")
    return dict(tools=versions, xumi=str(SOURCE.relative_to(ROOT)), source=digest(SOURCE), sources=sources,
                boards={key: digest(work/f"{key}.xumt") for key in timing}, paths=paths,
                rejected={"ungated": "E_CTRL_BIND", "missing_removal": "E_CTRL_MODEL",
                          "reset_io_budget": "E_TIMING_TARGET"}, **reference)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    parser.add_argument("--libs", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--record", type=new_report, metavar="NEW_FILE")
    mode.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    output = ROOT/"target/timing-controls"
    output.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(dir=output))
    print(f"Artifacts: {work}", flush=True)
    result = measure(work, args.compiler.resolve(), libraries(args.libs.resolve()))
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    (work/"results.json").write_text(text)
    saved = HERE/"results.json"
    if args.record:
        save_report(args.record, text)
    if args.compare and text != saved.read_text():
        raise SystemExit(f"E_CTRL_REFERENCE: inspect diff -u {saved} {work}/results.json")
    print(f"Verified {len(FORMATS)} paths × {len(CASES)} corners × {len(SCENES)} cases including negative controls")


if __name__ == "__main__":
    main()

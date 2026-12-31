"""Rebuild paired UP5K DSP cases, preserving both functional and coverage evidence."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from ..stage7d.measure import digest
from ..stage53db.__main__ import MODEL, mapped
from ..stage53db.library import PARAMS, TIMING, parameters, pinned, read
from ..syntax.verify_rtl import run
from . import external, internal
from .replay import replay
from .route import route


HERE = Path(__file__).resolve().parent


def exercise(work, patched, template, model, ice, mode, codes, table, prior):
    config = parameters(codes[mode])
    key = "_".join(mode.split("_")[:5]) + "_BYPASS"
    bypass = parameters(codes[key])
    stages = prior["added_stages"]
    route(work, patched, template, config, bypass, stages)
    original, other = work / "internal", work / "external"
    require(digest(original / "test.asc") == prior["new_asc"], "changed 53db placement")
    hidden = internal.check(original, config, table, mode, ice, model)
    require(hidden["boundary"] == prior["fresh"] and len(hidden["observable_stages"]) == stages,
            "changed 53db boundary or stage count")
    visible = external.check(other, bypass, table[key], stages)
    digital = replay(work, model, bool(config["A_SIGNED"]), stages)
    hashes = {f"{name}/{file}": digest(work / name / file)
              for name in ("internal", "external") for file in ("test.asc", "timing.sdf")}
    hashes["external/checks.json"] = digest(other / "checks.json")
    return dict(code=codes[mode], bypass=key, stages=stages, internal=hidden,
                external=visible, simulation=digital, hashes=hashes)


def failures(root, codes, table):
    mode = "SB_MAC16_MUL_U_16X16_ALL_PIPELINE"
    work = root / mode / "external"
    key = "SB_MAC16_MUL_U_16X16_BYPASS"
    config = parameters(codes[key])
    faults = {}

    def reject(name, message, test):
        try:
            test()
        except ValueError as exc:
            require(str(exc) == message, str(exc))
            faults[name] = message
        else:
            raise ValueError(f"missed {name}")

    top = json.loads((work / "routed.json").read_bytes())["modules"]["top"]
    reject("stage", "register reset, clock or alias", lambda: external.trace(top, config, 2))
    bits = top["ports"]["result"]["bits"]
    bits[:2] = reversed(bits[:2])
    reject("swap", "wrong output order", lambda: external.trace(top, config, 3))
    data = table[key].copy()
    del data["A[0]", "O[0]"]
    reject("missing", "missing or wrong DSP combinational delay",
           lambda: external.check(work, config, data, 3))
    # Observe genuine early output by replaying a two-stage implementation
    # against the three-stage history, without editing the timing report.
    two = root / "SB_MAC16_MUL_U_16X16_IM_BYPASS" / "external"
    out = root / "fault"
    out.mkdir()
    shutil.copyfile(work.parent / "vectors.hex", out / "vectors.hex")
    (out / "short").mkdir()
    early = run(out / "short", "vvp", two / "physical.vvp")
    require(early.startswith("DIFF 9 after "), "unexpected first latency mismatch")
    faults["early"] = early.splitlines()[0]
    return faults


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "icestorm", "patched", "out"):
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--jobs", type=int, default=4)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    compiler, patched, ice = (p.resolve(strict=True) for p in (args.compiler, args.patched, args.icestorm))
    model = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve() / "share/yosys/ice40/cells_sim.v"
    pinned(model, MODEL)
    codes, table = read(ice)
    prior = json.loads((HERE.parent / "stage53db/results.json").read_bytes())["cases"]
    active = sorted(name for name, code in codes.items() if parameters(code)["A_REG"])
    require(len(active) == 6, "registered multiplier mode count")
    templates = {k: mapped(root / k, compiler, k == "S") for k in "US"}
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys", "iverilog", "vvp")}
    tools.update(patched=digest(patched), compiler=digest(compiler), model=MODEL, modes=PARAMS, timings=TIMING)
    with ThreadPoolExecutor(args.jobs) as pool:
        tasks = {k: pool.submit(exercise, root / k, patched, templates[k.split("_")[3]],
                                model, ice, k, codes, table, prior[k]) for k in active}
        cases = {k: task.result() for k, task in tasks.items()}
    result = dict(tools=tools, cases=cases, rejects=failures(root, codes, table))
    (root / "results.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    if args.compare:
        previous = json.loads((HERE / "results.json").read_bytes())
        for key in ("compiler", "patched"):
            if previous["tools"][key] != tools[key]:
                print(f"Comparing different {key} builds.")
                previous["tools"][key] = tools[key]
        require(result == previous, "changed stage 59 result")
    for k, row in cases.items():
        print(k, row["internal"]["data_setup"], len(row["internal"]["missing"]),
              row["external"]["data_setup"], row["external"]["slack_ps"], "ps")


if __name__ == "__main__":
    main()

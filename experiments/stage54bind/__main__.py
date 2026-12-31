"""Replay the Xumi, bound and mapped designs, or audit a saved summary."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import tomllib

from . import EXAMPLE, HERE, ICE, LOCAL, ROOT, controls, predict, require, run, stimuli
from .faults import MUTATIONS, faults
from .mapping import check
from .trials import design, digest, same_name


def sources():
    files = [EXAMPLE/"Bank.xum", ICE/"package.toml", HERE/"bench.sv", LOCAL/"package.toml"]
    files += [LOCAL/file for file in tomllib.loads((LOCAL/"package.toml").read_text())["files"].values()]
    return {str(path.relative_to(ROOT)): digest(path) for path in files}


def audit(report):
    require(report["sources"] == sources(), "fixture changed")
    require(re.fullmatch("[0-9a-f]{64}", report["compiler"]), "missing compiler digest")
    require(report["tools"]["iverilog"] and report["tools"]["yosys"], "missing tool versions")
    lock = tomllib.loads((ICE/"package.toml").read_text())
    require({spec["model_sha256"] for spec in lock["bindings"].values()} == {report["ice40"]},
            "wrong external model")
    expected = {k: vals[-1] for k, vals in MUTATIONS.items()}
    expected.update(ambiguous="E_SELECT", wrong_device="E_SELECT", unknown_binding="E_SELECT",
                    missing_model="E_MODEL", wrong_digest="E_MODEL")
    require(report["rejected"] == expected and report["Bank"]["direct"]["verification_error"] == "E_SIM",
            "missing negative test")
    golden = controls(predict(stimuli()))
    require(report["same_name"] == dict(untouched="other$cells$logic$$SampleReg",
                                        selected="local$cells$logic$$SampleReg",
                                        original=golden, bound=golden), "same-name collision")
    for top, lanes in (("Bank", ("left", "right")), ("Rewired", ("first", "second"))):
        result = report[top]
        require(result["interpreter"] == dict(engine="interpreter", checked=48, samples=48, status="ok")
                and result["original"] == golden, f"{top}: missing baseline")
        for mode in (["lab", "ice40", "direct"] if top == "Bank" else ["lab", "ice40"]):
            test = result[mode]
            direct = mode == "direct"
            wanted = controls(predict(stimuli(), direct=direct))
            require(test["bound"] == wanted, f"{mode}: wrong controls")
            package = LOCAL if mode == "lab" else ICE
            manifest = tomllib.loads((package/"package.toml").read_text())
            instances = {f"{top}.{lane}.stage": "reg" for lane in lanes}
            instances[f"{top}.choose"] = "gate"
            require(test["sites"].keys() == instances.keys(), f"{mode}: wrong hierarchy")
            for path, key in instances.items():
                site = test["sites"][path]
                reg = key == "reg"
                call = site["call"]
                line = ((LOCAL/"Lane.xum") if reg else EXAMPLE/"Bank.xum").read_text().splitlines()[call["line"]-1]
                require(line[call["column"]-1:call["end_column"]-1] == path.split(".")[-1] and
                        site["source"] == ("Lane.xum" if reg else top+".xum") and
                        site["binding"] == manifest["name"]+"."+key and
                        site["cell"] == manifest["bindings"][key]["cell"] and
                        site["cases"] == (0 if direct else 16 if reg else 4) and
                        site["physical"] == path+".physical", f"{path}: stale site")
            if mode != "lab":
                require(test["mapped"] == wanted, f"{mode}: mapped replay")
                check(test["net"], lanes, direct)
        good = result["ice40"]["net"]["counts"]
        if top == "Bank":
            bad = result["direct"]["net"]["counts"]
            require(good == dict(bad, SB_LUT4=bad["SB_LUT4"]+2) and good["SB_DFFESR"] == 2,
                    "expected one additional compensation LUT per register")
        else:
            require(good == report["Bank"]["ice40"]["net"]["counts"], "rename changed resource counts")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    parser.add_argument("--ice40", type=Path, help="trusted cells_sim.v pinned by the package")
    parser.add_argument("--json", type=Path, help="write evidence after a full run")
    parser.add_argument("--check", action="store_true", help="audit the archived run without EDA tools")
    args = parser.parse_args()
    if args.check:
        if args.json or args.ice40:
            parser.error("--check reads only the archived summary")
        report = json.loads((HERE/"results.json").read_text())
    else:
        if not args.ice40:
            parser.error("pass --ice40 /path/to/cells_sim.v or use --check")
        model, compiler = args.ice40.resolve(), args.compiler.resolve()
        tools = dict(iverilog=run("iverilog", "-V").splitlines()[0], yosys=run("yosys", "-V").strip())
        report = dict(sources=sources(), compiler=digest(compiler), ice40=digest(model), tools=tools)
        with TemporaryDirectory(prefix="xumi bind tests ") as tmp:
            work = Path(tmp)
            report["Bank"] = design(work/"original", compiler, model)
            report["Rewired"] = design(work/"renamed", compiler, model, renamed=True)
            report["same_name"] = same_name(work/"collision", compiler)
            report["rejected"] = faults(work/"faults", compiler, model)
    audit(report)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    print(f"2 hierarchies x 48 edges + same-name test, each lane 16/16, direct 14/16, {len(report['rejected']) + 1} rejections")


if __name__ == "__main__":
    main()

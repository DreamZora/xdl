"""Compare the sealed baseline and migrated timing declarations on exactly the same circuit."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from experiments.stage57sta.reference import CORNERS, digest, fingerprint, require
from experiments.stage61.__main__ import PKG, invoke
from . import DESIGN, PROJECT
from .first import check, observe
from .hardware import HERE, simulate


def exercise_logic(root, compiler):
    results = {}
    for label in ("clean", "priority", "polarity"):
        fault = None if label == "clean" else label
        plain = simulate(root/("scene-"+label), compiler, False, fault)
        native = simulate(root/("reset-"+label), compiler, True, fault)
        require(plain == native, f"{label}: timing declarations changed hardware")
        results[label] = native
    return results


def inventory(report):
    resources = report["resources"]
    identifiers = {"FaultLog.status.active[0]": "s", "FaultLog.status.xumi$notice$meta[0]": "m",
                   "FaultLog.status.notice[0]": "d"}
    regs = {k: identifiers[v[0]["signal"]] for k, v in resources["aliases"].items()}
    require(len(regs) == 3 and set(regs.values()) == {"s", "m", "d"}, regs)
    require({regs[k]: v for k, v in resources["sync_controls"].items()}
            == dict(s="clear_n", m="blank", d="blank"), "wrong reset consumers")
    require({regs[k]: v for k, v in resources["registers"].items()}
            == dict(s="sense", m="display", d="display"), "wrong clocks")

    def logical(pin):
        return regs[pin.split("/")[0]] if "/" in pin else pin

    pairs = {("clear_n", "s"), ("erase", "s"), ("fault", "s"), ("s", "s"), ("s", "latched"),
             ("s", "m"), ("m", "d"), ("blank", "m"), ("blank", "d"), ("d", "alarm")}
    require({(logical(a), logical(b)) for a, b in resources["pairs"]} == pairs, "changed graph")
    require(set(report["views"]) == set(CORNERS), "missing corner")
    all_points = {}
    for corner, view in report["views"].items():
        rows = view["points"]
        require(len(rows) == 20 and {(logical(p["start"]), logical(p["end"]), p["mode"]) for p in rows}
                == {(a, b, check) for (a, b) in pairs for check in ("min", "max")}, "changed checks")
        for p in rows:
            require(p["status"] == ("VIOLATED" if float(p["slack_ns"]) < 0 else "MET"), p)
        all_points[corner] = rows
    return dict(points=all_points, netlist=report["artifacts"]["mapped.v"], resources=resources,
                status=report["status"], ports=report["ports"])


def changed(rows, tight):
    require(rows["status"] == "met" and tight["status"] == "violated", "wrong result")
    require(rows["netlist"] == tight["netlist"] and rows["resources"] == tight["resources"],
            "changed mapping")
    views = {}
    for name, points in rows["points"].items():
        differences = []
        for a, b in zip(points, tight["points"][name], strict=True):
            require(a["status"] == "MET", a)
            if a["start"] == "blank" and a["mode"] == "max":
                require(b["status"] == "VIOLATED" and a["end"] == b["end"] and a["start"] == b["start"]
                        and a["mode"] == b["mode"] and a["required_fs"] == b["required_fs"], b)
                differences.append(b)
            else:
                require(a == b, (a, b))
        require(len(differences) == 2, differences)
        views[name] = dict(all_points=fingerprint(points), tightened=fingerprint(tight["points"][name]),
                           observed=len(points), changed=differences,
                           worst={m: min((p["slack_ns"] for p in points if p["mode"] == m), key=float)
                                  for m in ("min", "max")})
    return views


def task(args, root):
    lock = root/"lock"
    invoke([args.compiler, "--extension", PKG, "--emit", "extension-lock", "-o", lock])
    command = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PKG,
               "--locked", lock, "--run", "ihp.sg13g2:dual", "--", *PROJECT,
               "--liberty", args.liberty, "--compiler", args.compiler]
    reports, diagnostics = {}, {}
    scene = (HERE/"fixture.toml").read_text()
    reset = (HERE/"resets.xumt").read_text()
    source_roles = {}
    for style in ("scene", "reset"):
        native = style == "reset"
        data = reset if native else scene
        a, b = ("rising(sense)", "rising(display)") if native else ('clock = "sense"', 'clock = "display"')
        trials = {"ok": data, "swap": data.replace(a, "@").replace(b, a).replace("@", b),
                  "invert": data.replace("375ps", "-30ps") if native else data.replace("0.375", "-0.03"),
                  "drop": data.partition("    reset blank")[0]+"}\n" if native else data.partition("[resets.blank]")[0],
                  "late": data.replace("250ps", "15000ps") if native else data.replace("0.25", "15")}
        require(len(set(trials.values())) == len(trials), "inactive mutation")
        diagnostics[style] = {}
        for label, trial in trials.items():
            dest = root/f"{style}-{label}"
            source = dest.with_suffix(".xumt" if native else ".toml")
            source.write_text(trial)
            extra = ["--timing", source] if native else []
            relation = DESIGN/"relation.toml" if native else source
            task_command = [*command, "--relation", relation, *extra]
            if label == "drop":
                partial = invoke([args.compiler, *PROJECT, *extra, "--emit", "timing"])
                remaining = sorted(partial["unconstrained_io"])
                require(remaining == (["blank"] if native else ["blank", "clear_n"]), remaining)
                source_roles[style] = remaining
            if native and label in ("swap", "invert"):
                check = subprocess.run([args.compiler, *PROJECT, *extra, "--emit", "timing"],
                                       text=True, capture_output=True, timeout=10)
                require(not check.stdout and check.returncode == 1 and f"{source}:2:" in check.stderr,
                        check.stderr)
                diagnostics[style][label] = check.stderr.strip().replace(str(source), source.name)
                continue
            if label in ("drop", "swap", "invert"):
                error = "E_RESET" if label == "swap" else "E_BUDGET"
                failed = subprocess.run([*task_command, "--out", dest], text=True, capture_output=True, timeout=90)
                require(failed.returncode == 2 and not dest.exists() and not failed.stdout
                        and json.loads(failed.stderr)["code"] == error, failed.stderr)
                diagnostics[style][label] = json.loads(failed.stderr)["error"]
                continue
            status = 1 if label == "late" else 0
            invoke([*task_command, "--out", dest], status)
            invoke([*task_command, "--verify-report", dest/"report.json"], status)
            record = json.loads((dest/"report.json").read_bytes())
            reports[style, label] = inventory(record)
            # Only direct per-port budgets and primary clocks. The two input sources
            # may change line order. The applied STA points are checked separately.
            reports[style, label]["sdc"] = fingerprint(sorted((dest/"design.sdc").read_text().splitlines()))
    for label in ("ok", "late"):
        require(reports["scene", label] == reports["reset", label], f"{label}: different mapping or STA")
    base = reports["scene", "ok"]
    for name, clock, lo, hi in (("clear_n", "sense", "-0.025", "0.375"), ("blank", "display", "0.125", "0.25")):
        item = base["ports"][name]
        require((item["clock"], item["min"], item["max"], item["reset"]) == (clock, lo, hi, True), item)
    return dict(views=changed(base, reports["scene", "late"]), diagnostics=diagnostics,
                resources=base["resources"], mapped=base["netlist"], libraries=record["liberty"],
                package=record["extension"], dropped_l0=source_roles,
                sdc={k: reports["scene", k]["sdc"] for k in ("ok", "late")})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("out", "compiler", "liberty"):
        cli.add_argument("--"+key, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(parents=True)
    args.compiler = args.compiler.resolve(strict=True)
    result = dict(compiler=digest(args.compiler), budgets=check(observe(args.compiler)),
                  logic=exercise_logic(args.out, args.compiler),
                  sta=task(args, args.out))
    (args.out/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    if args.compare:
        original = json.loads((HERE/"results.json").read_bytes())
        require(result == dict(original, compiler=result["compiler"]), "holdout result changed")
    for name, case in result["logic"].items():
        print(name, case["events"], case["errors"], case["first"])
    for corner, case in result["sta"]["views"].items():
        print(corner, case["observed"], case["worst"], len(case["changed"]))


if __name__ == "__main__":
    main()

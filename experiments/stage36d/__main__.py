"""Check a default and opt-in Xumi binary on exactly the same masked read_new design."""
import argparse
import json
from pathlib import Path

from xumi_tools.project import build
from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest, run
from ..stage36a.__main__ import hardware, measure
from ..stage36c import SOCKET, require, variant
from .replay import FORMATS, HERE, MODES, SIZES, four, known, parse


def snapshot(work, baseline, candidate):
    require((work/"Ram.xum").read_text() == variant("new", "mask"), "unexpected source")
    args = ("Ram.xum", "--image", "DATA=data.hex")
    original, trial = [build(work/"xumi.toml", exe, locked=True).artifacts
                       for exe in (baseline, candidate)]
    for artifact in ("ir", "timing", "signature"):
        require(trial[artifact] == original[artifact], f"unexpected {artifact} change")
    for fmt in FORMATS:
        require(trial[fmt] != original[fmt], "missing opt-in build")
        (work/f"trial.{fmt}").write_text(trial[fmt])
        parse(work, fmt, "trial."+fmt)
    for fmt in ("rtlil", "gates"):
        netlist, control = [run(work, exe, *args, "--emit", fmt) for exe in (candidate, baseline)]
        require(netlist == control, f"unexpected change to {fmt}")
        (work/f"{fmt}.il").write_text(netlist)
    run(work, candidate, *args, "--emit", "netmap", "-o", "trial.json")
    checked = json.loads(run(work, candidate, *args, "--verify-map", "trial.json",
                             "--verify-sv", "trial.sv", "--verify-v", "trial.v",
                             "--verify-rtlil", "rtlil.il", "--verify-gates", "gates.il"))
    require(checked["ok"] and set(checked["verified"]) == {"map", "sv", "v", "rtlil", "gates"},
            "incomplete map check")
    run(work, candidate, *args, "--verify-map", "map.json", log="stale.log", status=1)
    require("E_STALE_MAP:" in (work/"stale.log").read_text(), "stale baseline map accepted")
    generated = json.loads((work/"trial.json").read_bytes())["definitions"]["Ram"]["generated"]
    added = {}
    for reg, line in (("old_q", 10), ("hit_q", 10), ("data_q", 11), ("mask_q", 11)):
        entry = generated["xumi$cells$ram$"+reg]
        require(entry["role"] == reg and entry["source"]["line"] == line, f"wrong source for {reg}")
        added[reg] = entry
    files = ("trial.sv", "trial.v", "map.json", "trial.json", "rtlil.il", "gates.il")
    return dict(sha256={f: digest(work/f) for f in files}, registers=added, stale="E_STALE_MAP")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    baseline, candidate = [p.resolve(strict=True) for p in (args.baseline, args.candidate)]
    binaries = dict(baseline=digest(baseline), candidate=digest(candidate))
    require(binaries["baseline"] != binaries["candidate"], "identical compilers")
    base, model, versions = tools(out, resolve(MANIFEST))
    versions["sha256"]["cells_sim"] = digest(model)
    original = out/"default"
    control = measure(original, baseline, base, model, "new")
    require(control == json.loads((SOCKET/"results.json").read_bytes())["cases"]["new"],
            "36a placement failure or reference changed")
    audit = snapshot(original, baseline, candidate)
    physical = {}
    for fmt in FORMATS:
        result = hardware(out/fmt, original/f"trial.{fmt}", base, model)
        require(result["rtl"] == control["rtl"], "different edge samples")
        physical[fmt] = result
        print(fmt, result["mapped"], result["routed"], result["fmax_MHz"], flush=True)
    rtl = [known(out/f"w{w}", candidate, w, d) for w, d in SIZES]
    logic = {k: four(out/k, baseline, candidate, k) for k in MODES}
    print("cycles per format", sum(r["cycles"] for r in rtl),
          "four-state cycles", sum(r["cycles_per_format"] for r in logic.values()))
    require(binaries == dict(baseline=digest(baseline), candidate=digest(candidate)), "changed compiler")
    report = dict(compilers=binaries, tools=versions, default=control, audit=audit, hardware=physical,
                  known=rtl, four=logic, benches={f: digest(HERE/f) for f in ("known.sv", "four.sv")})
    (out/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        changed = [k for k, value in prior.pop("compilers").items() if binaries[k] != value]
        print("different compiler builds", changed)
        report.pop("compilers")
        require(report == prior, "different 36d output or toolchain")


if __name__ == "__main__":
    main()

"""Read-only budget audit of explicitly selected EG4 comparison archives."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..joint import CASES, REVISION, mount

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--routes", type=int, help="matching union-prepare and union-native run number")
    cli.add_argument("--modes", type=int, help="matching modes-model and modes-prod run number")
    cli.add_argument("--mode-ownership", action="store_true", help="audit the E7 shared controls")
    cli.add_argument("--combined", metavar="RUN=GROUP,...", help="verify connected-RUN as well")
    args = cli.parse_args()
    archive = args.archive.resolve(strict=True)
    carry = archive/"tdcarry"
    pads = archive/"tdpads"
    out = args.out.resolve()
    require(out.parent == carry and out.name.startswith("whole-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    out.mkdir()
    shared = inspector()
    mount(shared, HERE/"check.py", "prior.py")
    mount(shared, HERE/"inventory.py", "inventory.py")
    for name in ("scope.py", "claims.py"):
        mount(shared, HERE/name, name)
    sources = dict(
        original=(carry/"join-1/model/expanded", carry/"join-prod-1/expanded"),
        reset=(carry/"reset-plan-2/data", carry/"reset-native-2"),
        ties=(carry/"tieoffs-model-2/data", carry/"tieoffs-native-2"),
        helper=(carry/"helper-graph-1/data", carry/"helper-native-1"),
        output=(pads/"plan-2/data", pads/"native-2"))
    if args.routes is not None:
        sources["routes"] = (carry/f"union-prepare-{args.routes}/data", carry/f"union-native-{args.routes}")
    if args.modes is not None:
        model = carry/f"modes-model-{args.modes}/data"
        sources["modes"] = model, carry/f"modes-prod-{args.modes}"
        mount(shared, model/"extra.json", "extra.json")
    if args.mode_ownership:
        require(args.modes == 1, "requires the first verified mode package")
        mount(shared, carry/"modes-verify-1/report.json", "verified.json")
    combined = ""
    if args.combined:
        require(args.combined.count("=") == 1, "expected RUN=GROUP,...")
        run_id, _, combined = args.combined.partition("=")
        requested = set(combined.split(","))
        optional = {"taps","enables","leaves","fx","unused","ingress","boundary","arcs","pad_reset","l_enable"}
        require(run_id.isdecimal() and requested <= (sources.keys() - {"original"}) | optional, "groups")
        for key,required in (("pad_reset","arcs"), ("l_enable","enables"), ("boundary","unused")):
            require(key not in requested or required in requested, f"{key} requires {required}")
        if "arcs" in requested:
            mount(shared, carry/"connected-13/data/device.toml", "prior-edges.toml")
            for case in CASES:
                for file in ("report.json","layout.json"):
                    mount(shared, carry/"connected-13"/case/"delivery"/file, f"old/{case}/{file}")
        if "boundary" in requested:
            mount(shared, carry/"transport-inv-train-2/data/fields.json", "boundary.json")
            mount(shared, pads/"activation-1/data/extra.json", "activation.json")
        if "taps" in requested:
            mount(shared, carry/"modes-taps-check-1/data/extra.json", "taps.json")
        if "enables" in requested:
            mount(shared, carry/"whole-fields-1/extra.json", "enables.json")
        for label, origin in (("leaves","whole-switches-1/extra.json"),
                              ("fx","edge-fx-3/private/exits.json"),
                              ("arcs","modes-arc-fields-1/data/switches.json"),
                              ("pad_reset","modes-reset-2/data/switches.json"),
                              ("l_enable","modes-enable-fields-2/data/sites.json"),
                              ("ingress","modes-ingress-analysis-2/data/extra.json"),
                              ("unused","transport-policies-2/fields.json")):
            if label in requested:
                mount(shared, carry/origin, label+".json")
        merged = carry/("connected-"+run_id)
        sources["combined"] = merged/"data", merged
    mount(shared, pads/"control-read-1/samples/codes.json", "codes.json")
    mount(shared, pads/"direct-2/base/td/design.bit", "output.bit")
    for case in CASES:
        mount(shared, carry/"join-td-1"/case/"td/design.bit", case+".bit")
        if "ingress" in combined.split(","):
            mount(shared, carry/"join-td-1"/case/"td/check.pnl", case+".pnl")
    for name,(model, native) in sources.items():
        mount(shared, model/"device.toml", name+"/device.toml")
        if name == "combined":
            mount(shared, native/"report.json", name+"/producer.json")
            if (native/"revision.txt").is_file():
                mount(shared, native/"revision.txt", name+"/revision.txt")
        else:
            root = native.parent if name == "original" else native
            mount(shared, root/"revision.txt", name+"/revision.txt")
        for case in (("base",) if name == "output" else CASES):
            for file in ("image.bit", "layout.json", "report.json", "circuit.json"):
                mount(shared, native/case/"delivery"/file, f"{name}/{case}/{file}")
    proc = run([*shared, "/usr/bin/python3", "-SB", "/claims.py", REVISION, combined, *sources],
               out/"private.log")
    save_report(out/"report.json", proc.stdout)
    require(proc.returncode == 0, "increment audit")


if __name__ == "__main__":
    main()

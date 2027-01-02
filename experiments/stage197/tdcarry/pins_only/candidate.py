"""Run the frozen five compact dividers and their recovery against a new Actions kit."""
import argparse
import json
import os
from pathlib import Path
import re
from subprocess import TimeoutExpired

from ....evidence import read_bytes, read_json
from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdpins.compare import run
from ..joint import CASES, REVISION, mount
from ..replay import calibration
from .variants import samples

HERE = Path(__file__).resolve().parent
SOURCE = Path("experiments/stage197")
FROZEN = "4b2d7deda360d062b3fada65614d0b22797e47a923d65a0c4100c41ccb2f855b"
CONNECTED = "72dd4fbbe82bd54829614cd4ad613037a093064cb14f0fa869ae1e7402ed1d25"
SPLIT = "bb2f4931bfb028e76d30b1411a700d262a13520f618e48b69386b81c047f4819"
COMPLETE = "eb1ccbaa2dc3b9d730458208fb257503dabde522f2772e4c7eb12eda5d263055"
SPLIT_INPUT = "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757"
PACKAGES = {"three": ("pinless-prepared-1/data", "pinless-produced-1/three"),
            "connected": ("connected-3/data", "connected-3")}


def designs(complete):
    folder = SOURCE/"tdcarry/pins_only"
    require((HERE/"variants.py").read_bytes() == read_bytes(FROZEN, folder/"variants.py"), "variant derivation")
    source = read_bytes(FROZEN, folder/"divider.xum").decode()
    original = read_bytes(FROZEN, "experiments/stage194/eg4/yadan_blink.xum").decode()
    report = read_json(FROZEN, folder/"evidence/c42003f1/report.json")
    expected = report["variants"]
    snippets = dict(samples(source, original))
    require(report["revision"] == REVISION and list(expected) == list(snippets), "historical cases")
    for label, snippet in snippets.items():
        status = "delivered" if label == "restored" else "E_IMPLEMENT"
        require(expected[label]["status"] == status, "historical result")
        name = "yadan_blink.xum" if label == "original" else "divider.xum"
        if label == "restored":
            if complete:
                name, snippet = "yadan_blink.xum", original
            wrong, edits = re.subn(r"\bled\b", "led_other", snippet)
            require(edits == 2, "missing port negative control")
            yield "wrong_port", name, wrong
        yield label, name, snippet


def produce(args, kit, carry, cases, identity):
    exe = (kit/"xumi").resolve(strict=True)
    tools = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    attempts = {}
    for package, (data, baseline) in args.packages.items():
        folder = args.out/package
        folder.mkdir()
        pins, pack = carry/data/"base.json", carry/baseline/"pack"
        attempts[package] = {}
        for label, name, text in cases:
            dest = folder/label
            dest.mkdir()
            save_report(dest/name, text)
            try:
                result = run(["--bind", dest, "/work", *tools, "--ro-bind", dest/name, "/work/"+name,
                              "--ro-bind", pack, "/part", "--ro-bind", pins, "/pins.json",
                              "/xumi", "implement", name, "--pins", "/pins.json",
                              "--device-data", "/part", "--seed", "1", "--out", "delivery"],
                             dest/"implement.log")
                code, output = result.returncode, result.stdout
            except TimeoutExpired as exc:
                code, output = "timeout", (exc.stdout or b"").decode(errors="replace")
                save_report(dest/"implement.log", (exc.stderr or b"").decode(errors="replace"))
            save_report(dest/"stdout", output)
            attempts[package][label] = code
    save_report(args.out/"production.json", json.dumps(dict(identity=identity, attempts=attempts), indent=2)+"\n")


def compare(args, carry, cases, identity):
    raw = (args.production or args.out).resolve(strict=True)
    require(raw.parent == carry and raw.name.startswith("pinless-"), "private inputs")
    require(json.loads((raw/"production.json").read_bytes())["identity"] == identity, "producer identity")
    args.original = args.archive/"tddata"
    args.fields = args.archive/"tdhalves/d057b06b/fields.json"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    cmd = calibration(args)
    for src in cmd:
        if isinstance(src, Path) and src.suffix == ".py":
            rel = src.relative_to(HERE.parents[3])
            require(src.read_bytes() == read_bytes(FROZEN, rel), f"calibration reader changed: {rel}")
    # Keep the old signature, route and bit readers at their first revisions.
    # Do not mount their optional large routing training sets or TD binaries.
    readers = args.out/"readers"
    readers.mkdir()
    modules = dict(whole="tdcarry/whole/check", connected="tdcarry/connected/worker",
                   comparison="tdcarry/pins_only/compare", prepare="tdcarry/pins_only/prepare",
                   literal="tdpads/selection", logic="tdcarry/audit", fanout="tdclock/fanout_check",
                   paths="tdroutes/divider/paths", routes="tdroutes/divider/read", learn="tdroutes/divider/learn")
    modules.update({name:"tdroutes/"+name for name in ("coverage","tiles","conductors","gaps","sources","separate")})
    modules.update({name:"tdcarry/"+name for name in ("edit","joined","model")})
    if args.branch:
        modules["boundary"] = "tdcarry/connected/boundary"
        mount(cmd, carry/"transport-policies-2/fields.json", "unused.json")
        mount(cmd, carry/"transport-inv-train-2/data/fields.json", "fixed.json")
        mount(cmd, args.archive/"tdpads/activation-1/data/extra.json", "output.json")
    for alias, module in modules.items():
        revision = identity["connected"] if alias in ("whole", "connected", "boundary") else FROZEN
        save_report(readers/(alias+".py"), read_bytes(revision, SOURCE/(module+".py")).decode())
        mount(cmd, readers/(alias+".py"), alias+".py")
    save_report(readers/"cases.json", json.dumps(CASES))
    mount(cmd, readers/"cases.json", "cases.json")
    save_report(readers/"snippets.json", json.dumps(cases))
    mount(cmd, readers/"snippets.json", "snippets.json")
    mount(cmd, HERE/"candidate_check.py", "candidate_check.py")
    mount(cmd, carry/"join-plans-2/inputs/base.pnl", "requested.pnl")
    mount(cmd, carry/"join-td-1/base/td/design.bit", "reference.bit")
    mount(cmd, carry/"join-td-1/base/td/check.pnl", "reference.pnl")
    mount(cmd, carry/"pinless-short-1/revision.txt", "old/revision.txt")
    if args.branch:
        root = carry/args.packages[args.branch][1]
        if args.branch == "complete":
            mount(cmd, carry/"modes-reset-2/data/switches.json", "reset.json")
            mount(cmd, carry/"modes-enable-fields-2/data/sites.json", "extension.json")
            mount(cmd, carry/"whole-fields-1/extra.json", "enable.json")
        entry = "08cc15e4" if args.branch == "complete" else "c00fe240"
        frozen = read_bytes(identity["connected"], SOURCE/"tdcarry/connected/evidence"/entry/"report.json")
        save_report(readers/"baseline.json", frozen.decode())
        mount(cmd, readers/"baseline.json", "baseline.json")
        mount(cmd, root/"revision.txt", "branch/revision.txt")
        mount(cmd, root/"report.json", "branch/report.json")
    else:
        mount(cmd, carry/"pinless-produced-1/revision.txt", "three/revision.txt")
        mount(cmd, carry/"connected-3/report.json", "connected/report.json")
    for label, name, _ in cases:
        if label != "wrong_port":
            historical = "original" if name == "yadan_blink.xum" else label
            mount(cmd, carry/"pinless-short-1"/historical/name, "old/"+label+"/"+name)
    for package, (data, baseline) in args.packages.items():
        mount(cmd, carry/data/"device.toml", package+"/device.toml")
        mount(cmd, carry/data/"base.json", package+"/pins.json")
        mount(cmd, carry/baseline/"base/delivery", package+"/prior")
        mount(cmd, raw/package, "candidate/"+package)
    mount(cmd, raw/"production.json", "candidate/production.json")
    checked = run([*cmd, "/usr/bin/python3", "-SB", "/candidate_check.py", args.branch or "initial"],
                  args.out/"audit.log")
    save_report(args.out/"report.json", checked.stdout)
    require(checked.returncode == 0, "audit failed; see private audit.log")
    return 0 if json.loads(checked.stdout)["passed"] else 1


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--revision", required=True)
    cli.add_argument("--run", type=int, required=True)
    branch = cli.add_mutually_exclusive_group()
    branch.add_argument("--split", action="store_const", const="split", dest="branch",
                        help="separate 57-cell split-entry graph trial")
    branch.add_argument("--complete", action="store_const", const="complete", dest="branch",
                        help="original lamp with all main-frame records, including rollback")
    cli.add_argument("--production", type=Path, help="audit an existing production directory without re-running Xumi")
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    carry = args.archive/"tdcarry"
    args.out = args.out.resolve()
    require(args.out.parent == carry and args.out.name.startswith("pinless-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    kit = args.archive/f"eg4-{args.run}"
    require(re.fullmatch("[0-9a-f]{64}", args.revision) and args.revision not in (REVISION, SPLIT_INPUT) and
            (kit/"revision.txt").read_text().strip() == args.revision, "Actions revision")
    os.umask(0o077)
    args.out.mkdir()
    cases = list(designs(args.branch == "complete"))
    args.packages = PACKAGES
    reader = CONNECTED
    if args.branch:
        folder, reader = ("connected-16", COMPLETE) if args.branch == "complete" else ("connected-14", SPLIT)
        args.packages = {args.branch: (folder+"/data", folder)}
        cases = [row for row in cases if row[0] in ("original", "wrong_port", "restored")]
    identity = dict(run=args.run, revision=args.revision, baseline=SPLIT_INPUT if args.branch else REVISION,
                    inputs=FROZEN, connected=reader)
    if not args.production:
        produce(args, kit, carry, cases, identity)
    return compare(args, carry, cases, identity)


if __name__ == "__main__":
    raise SystemExit(main())

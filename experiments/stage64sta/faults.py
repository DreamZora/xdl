"""Replay four constraints on private copies of the SG13G2 delivery.

Cut reset to the high queue bit, remove the low-to-high data path, or
tighten only the high output bit. In the reviewed case swap the request
waiver for the local queue path, preserving the observation count.
"""
import argparse
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from experiments.stage57sta.reference import CORNERS, digest, require
from experiments.stage61faults.__main__ import constraints, run_view
from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, LIBRARY_PREFIX

ARCHIVE = Path(__file__).with_name("faults.json")


def changes(module, reviewed):
    # Derive the checks directly from the physical Q wires, independent of the
    # adapter's source map, CDC inventory and waiver list.
    def reg(name, bit=0):
        q = module["netnames"][name]["bits"][bit]
        cell, = (k for k, c in module["cells"].items() if c["connections"].get("Q") == [q])
        return cell

    lo, hi = reg("queue.count"), reg("queue.count", 1)
    require(lo != hi, "shorted queue state")
    local = f"set_false_path -from [get_pins {lo}/CLK] -to [get_pins {hi}/D]"
    local_paths = {f"{lo}/Q {hi}/D {mode}" for mode in ("min", "max")}
    if reviewed:
        req, first = reg("link.req"), reg("link.xumi$arrived$meta")
        old = f"set_false_path -from [get_pins {req}/CLK] -to [get_pins {first}/D]"
        restore = {f"{req}/Q {first}/D {mode}" for mode in ("min", "max")}
        yield "swap", old, local, local_paths, restore
    else:
        reset = f"set_false_path -from [get_ports tx_rst] -to [get_pins {hi}/D]"
        yield "reset", "", reset, {f"tx_rst {hi}/D {mode}" for mode in ("min", "max")}, set()
        yield "local", "", local, local_paths, set()
        delay = "set_output_delay -clock tx_clk -max 0.25 [get_ports {queued[1]}]"
        yield "budget", "", delay, {f"{hi}/Q queued[1] max"}, set()


def paths(log):
    """Read raw SI values, including all queries without a path."""
    rows = re.findall(r"^CHECK (.+)\n(?:OBSERVED .+\nPATH_SECONDS (.+)|MISSING)$", log, re.M)
    require(len(rows) == len(dict(rows)) == log.count("\nCHECK ") == 154 and "slack (VIOLATED)" not in log,
            "malformed or violating view")
    return dict(rows)


def scenario(folder, libs, reviewed):
    report = json.loads((folder/"report.json").read_bytes())
    require(report["top"] == "BufferedMeter" and report["status"] == "met"
            and report["relation"]["kind"] == ("asynchronous" if reviewed else "related")
            and report["tools"]["sta"]["sha256"] == digest(Path(shutil.which("sta"))), "wrong design")
    for file, checksum in report["artifacts"].items():
        require(checksum == digest(folder/file), file)
    module = json.loads((folder/"cells.json").read_bytes())["modules"]["BufferedMeter"]
    sdc = (folder/"design.sdc").read_text()
    edits, views = {}, {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copyfile(folder/"mapped.v", work/"mapped.v")
        for corner in CORNERS:
            shutil.copyfile(libs/(LIBRARY_PREFIX+corner+".lib"), work/"view.lib")
            require(digest(work/"view.lib") == LIBRARIES[corner], corner)
            script = corner+".tcl"
            shutil.copyfile(folder/script, work/script)
            base = run_view(work, corner, report, sdc, None)
            require(base == tuple((folder/f"{corner}.{ext}").read_text() for ext in ("log", "sdc", "precise.sdc")),
                    "baseline differs from delivery")
            before = paths(base[0])
            measured = sum(map(bool, before.values()))
            require(measured == (150 if reviewed else 154), "wrong baseline")
            control = constraints(base[1])
            cases = {}
            for name, old, new, affected, restored in changes(module, reviewed):
                require(not old or sdc.count(old) == 1, old)
                modified = sdc.replace(old, new) if old else sdc + new + "\n"
                budget = name == "budget"
                code = "E_DELAY" if budget else "E_COVERAGE"
                log, sdc_out, _ = run_view(work, corner, report, modified, code)
                after = paths(log)
                require(before.keys() == after.keys(), "different queries")
                lost = sorted(k for k in before if before[k] and not after[k])
                found = sorted(k for k in before if after[k] and not before[k])
                changed = [k for k in before if before[k] and after[k] and before[k] != after[k]]
                require(set(found) == restored and set(changed if budget else lost) == affected
                        and not (lost if budget else changed), (name, lost, found, changed))
                effective = constraints(sdc_out)
                added, removed = list((effective-control).elements()), list((control-effective).elements())
                require(len(added) == 1 and len(removed) == int(bool(old) or budget), (added, removed))
                edit = dict(added=added, removed=removed, code=code)
                require(edits.setdefault(name, edit) == edit, "corner-specific effective SDC")
                cases[name] = dict(observed=sum(map(bool, after.values())), lost=lost, restored=found,
                                   changed={k: [before[k], after[k]] for k in changed})
            require(base == run_view(work, corner, report, sdc, None), "failed to restore baseline")
            views[corner] = dict(observed=measured, cases=cases)
    return dict(edits=edits, views=views, sdc=digest(folder/"design.sdc"), mapped=digest(folder/"mapped.v"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("design", "reviewed", "liberty"):
        parser.add_argument("--"+arg, type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    data = dict(related=scenario(args.design, args.liberty, False), reviewed=scenario(args.reviewed, args.liberty, True))
    require(data["related"]["mapped"] == data["reviewed"]["mapped"], "different mappings")
    if args.compare:
        require(data == json.loads(ARCHIVE.read_bytes()), "changed SDC rejection or observations")
    if args.out:
        with args.out.open("x") as output:
            print(json.dumps(data, indent=2, sort_keys=True), file=output)
    for name, result in data.items():
        print(name, len(result["edits"])*len(result["views"]), "rejections across three views")


if __name__ == "__main__":
    main()

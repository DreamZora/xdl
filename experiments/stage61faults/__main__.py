"""Replay the real dual-clock Tcl queries against a single SDC change at a time."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage57sta.reference import CORNERS, digest, require
from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, LIBRARY_PREFIX

HERE = Path(__file__).resolve().parent


def edits(module, reviewed):
    # Read actual Q pin connectivity, without using the adapter's waiver list.
    def register(name):
        bits = module["netnames"]["link." + name]["bits"]
        reg, = (key for key, cell in module["cells"].items() if cell["connections"].get("Q") == bits)
        return reg

    def cut(signal, target):
        return f"set_false_path -from [get_pins {register(signal)}/CLK] -to [get_pins {register(target)}/D]"

    a, b = "xumi$arrived$meta", "xumi$confirmed$meta"
    first, second = cut("req", a), cut(a, "arrived")
    if reviewed:
        # Keep the other waiver and the total count. Only the endpoints differ.
        yield "same_count", first, second, "E_COVERAGE"
        return
    yield "first", "", first, "E_COVERAGE"
    yield "second", "", second, "E_COVERAGE"
    yield "no_connection", "", cut(a, b), "E_SDC"
    yield "offer", "", "set_input_delay -clock tx_clk -max 0.3 [get_ports offer]", "E_DELAY"
    yield "reset", "", "set_input_delay -clock rx_clk -min 0.12 [get_ports rx_rst]", "E_DELAY"
    yield "bit", "", "set_output_delay -clock rx_clk -min -0.09 [get_ports {received[2]}]", "E_DELAY"
    yield "fall", "-waveform {0 10}", "-waveform {0 9}", "E_CLOCK"
    yield "load", "", "set_load 0.10 [get_ports ready]", "E_SDC"
    yield "slew", "", "set_input_transition 0.15 [get_ports take]", "E_SDC"
    yield "fine_load", "", "set_load 0.05001 [get_ports ready]", "E_SDC"
    yield "fine_slew", "", "set_input_transition 0.10001 [get_ports take]", "E_SDC"
    yield "unit_load", "", "set_load 0.050001 [get_ports ready]", "E_SDC"
    yield "unit_slew", "", "set_input_transition 0.100001 [get_ports take]", "E_SDC"
    yield "sub_load", "", "set_load 0.0500001 [get_ports ready]", "E_SDC"
    yield "sub_slew", "", "set_input_transition 0.1000001 [get_ports take]", "E_SDC"


def constraints(sdc):
    # Fold continuations; use the constraints OpenSTA wrote back, not our input.
    return Counter(line for line in re.sub(r"\\\n\s*", " ", sdc).splitlines()
                   if line and not line.startswith("#"))


def run_view(work, corner, report, sdc, code):
    from extensions.ihp.sg13g2.engine.dual.report import parse
    (work/"design.sdc").write_text(sdc)
    for filename in ("effective.sdc", "precise.sdc", "rounded.sdc"):
        (work/filename).unlink(missing_ok=True)
    proc = subprocess.run(["sta", "-no_init", "-no_splash", "-exit", corner+".tcl"],
                          cwd=work, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    log = proc.stdout
    require(proc.returncode == 0 and not re.search(r"^(Warning|Error):", log, re.M), log[-600:])
    effective = (work/"effective.sdc").read_text()
    precise = (work/"precise.sdc").read_text()
    token = report["views"][corner]["token"]
    try:
        view = parse(log, effective, report, corner, token, precise)
    except ValueError as error:
        require(code and str(error).startswith(code + ":"), (corner, code, str(error)))
    else:
        require(not code, f"accepted {code} fault")
        require(view == report["views"][corner], "changed baseline")
    return log, effective, precise


def observed(log):
    checks = re.findall(r"^CHECK (.*)$", log, re.M)
    missing = sorted(re.findall(r"^CHECK (.*)\nMISSING$", log, re.M))
    measured = log.count("\nPATH_SECONDS ")
    require(len(set(checks)) == len(checks) == len(missing)+measured == 124, "missing queries")
    return dict(measured=measured, missing=missing, violations=log.count("slack (VIOLATED)"))


def scenario(folder, libs, reviewed):
    report = json.loads((folder/"report.json").read_bytes())
    require(report["format"] == "xumi-dual-v1" and report["status"] == "met"
            and report["relation"]["kind"] == ("asynchronous" if reviewed else "related")
            and report["tools"]["sta"]["sha256"] == digest(Path(shutil.which("sta"))), "wrong design")
    for file in ["mapped.v", "cells.json", "design.sdc", *(name+".tcl" for name in CORNERS)]:
        require(digest(folder/file) == report["artifacts"][file], f"stale {file}")
    module = json.loads((folder/"cells.json").read_bytes())["modules"]["EventMeter"]
    sdc = (folder/"design.sdc").read_text()
    changes, views = {}, {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copyfile(folder/"mapped.v", work/"mapped.v")
        for corner in CORNERS:
            shutil.copyfile(libs/(LIBRARY_PREFIX+corner+".lib"), work/"view.lib")
            require(digest(work/"view.lib") == LIBRARIES[corner], "different Liberty file")
            # A third output exhibits loss from OpenSTA's ordinary four-place writeback.
            # It must not alter the baseline transcript or the six- and twelve-place SDCs.
            program = (folder/(corner+".tcl")).read_text()
            (work/(corner+".tcl")).write_text(program + "\nwrite_sdc -digits 4 -no_timestamp rounded.sdc\n")
            orig, effective, precise = run_view(work, corner, report, sdc, None)
            require(orig == (folder/(corner+".log")).read_text() and
                    effective == (folder/(corner+".sdc")).read_text() and
                    precise == (folder/(corner+".precise.sdc")).read_text(), "control differs from delivery")
            before = constraints(effective)
            rounded = (work/"rounded.sdc").read_bytes()
            baseline = re.findall(r"^PATH_SECONDS (.*)$", orig, re.M)
            control = observed(orig)
            require(control["measured"] == (120 if reviewed else 124) and not control["violations"], control)
            cases = {}
            for name, old, new, code in edits(module, reviewed):
                if old:
                    require(sdc.count(old) == 1, old)
                    changed = sdc.replace(old, new)
                else:
                    changed = sdc + "\n" + new + "\n"
                log, output, precise_out = run_view(work, corner, report, changed, code)
                result = observed(log)
                require(not result["violations"], f"unexpected real violation: {name}")
                if name.startswith(("fine_", "unit_", "sub_")):
                    require((work/"rounded.sdc").read_bytes() == rounded, "four-digit control differs")
                    times = re.findall(r"^PATH_SECONDS (.*)$", log, re.M)
                    result["changed_paths"] = sum(a != b for a, b in zip(baseline, times, strict=True))
                    require(result["changed_paths"], "precision fault did not affect any timing path")
                if name == "no_connection":
                    require(log == orig, "dead exception must not change any measured data")
                if code == "E_COVERAGE":
                    endpoints = re.findall(r"get_pins ([^]]+)", new)
                    lost = [f"{endpoints[0][:-3]}Q {endpoints[1]} {kind}" for kind in ("max", "min")]
                    require(sorted(set(result["missing"]) - set(control["missing"])) == lost, result)
                else:
                    require(result["missing"] == control["missing"], result)
                if name.startswith("sub_"):
                    require(effective == output, "six-digit control differs")
                    expected, after = constraints(precise), constraints(precise_out)
                else:
                    expected, after = before, constraints(output)
                added, removed = list((after-expected).elements()), list((expected-after).elements())
                require(len(added) == 1 and len(removed) == int(name not in ("first", "second", "no_connection")),
                        (name, added, removed))
                change = dict(added=added, removed=removed, diagnostic=code)
                require(changes.setdefault(name, change) == change, "corner-dependent SDC")
                cases[name] = result
            views[corner] = dict(control=control, faults=cases)
            if not reviewed:
                # A change too small to change OpenSTA's effective value need not be a timing fault.
                same = {}
                for field, line in [("load", "set_load 0.050000000001 [get_ports ready]"),
                                    ("slew", "set_input_transition 0.100000000001 [get_ports take]")]:
                    replay = run_view(work, corner, report, sdc+"\n"+line+"\n", None)
                    require(replay == (orig, effective, precise), "effective value changed")
                    same[field] = line
                views[corner]["same_effective_value"] = same
            restored = run_view(work, corner, report, sdc, None)
            require((orig, effective, precise) == restored, "failed restoration")
    return dict(changes=changes, views=views, sdc=digest(folder/"design.sdc"), mapped=digest(folder/"mapped.v"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("design", "reviewed", "liberty"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    version = subprocess.check_output(["sta", "-version"], text=True).strip()
    require(version == "2.0.17", version)
    result = dict(sta=version, libs=LIBRARIES, related=scenario(args.design, args.liberty, False),
                  reviewed=scenario(args.reviewed, args.liberty, True))
    require(result["related"]["mapped"] == result["reviewed"]["mapped"], "different netlists")
    if args.compare:
        require(result == json.loads((HERE/"results.json").read_bytes()), "changed SDC or observations")
    if args.out:
        with args.out.open("x") as stream:
            print(json.dumps(result, indent=2, sort_keys=True), file=stream)
    for key in ("related", "reviewed"):
        print(key, len(result[key]["changes"]), "rejections per corner")


if __name__ == "__main__":
    main()

"""Change actual constraints, not report text. Compare the old and current checks."""
import json
import re
import shutil
import subprocess

from experiments.stage57sta.reference import CORNERS, require
from experiments.stage61faults.__main__ import edits, observed
from extensions.ihp.sg13g2_v13.engine.dual import report as original
from extensions.ihp.sg13g2_v131.engine.dual import report as candidate
from extensions.ihp.sg13g2_v131.engine.timing.sg13g2 import LIBRARY_PREFIX


def mutations(module, reviewed):
    for name, old, new, code in edits(module, reviewed):
        if name in ("same_count", "no_connection", "sub_slew", "sub_load"):
            yield name, old, new, code
    if not reviewed:
        for name, pin, before, after in (
                ("data", "offer", "0.2", "0.2000001"),
                ("reset", "tx_rst", "0.1", "0.1000001"),
                ("output", "ready", "-0.05", "-0.0500001")):
            tail = f" [get_ports {{{pin}}}]"
            mode = "-max " if name == "data" else "-min "
            yield name, mode+before+tail, mode+after+tail, "E_SDC"
        yield "phase", "{0 5}", "{0 5.0000004}", "E_SDC"
        yield "same_float", "-max 0.2 [get_ports {offer}]", "-max 0.200000000001 [get_ports {offer}]", None


def check(parser, arguments):
    try:
        parser.parse(*arguments)
    except ValueError as exc:
        return str(exc).partition(":")[0]
    return None


def path_times(log):
    rows = re.findall(r"^CHECK (.+)\nOBSERVED .+\nPATH_SECONDS (.+)$", log, re.M)
    require(len(rows) == len(dict(rows)) == observed(log)["measured"], "ambiguous path identity")
    return dict(rows)


def run(folder, libs, work):
    report = json.loads((folder/"report.json").read_bytes())
    module = json.loads((folder/"cells.json").read_bytes())["modules"]["EventMeter"]
    reviewed = report["relation"]["kind"] == "asynchronous"
    original_sdc = (folder/"design.sdc").read_text()
    results = {}
    for name, old, new, code in mutations(module, reviewed):
        require(not old or original_sdc.count(old) == 1, name)
        changed = original_sdc.replace(old, new) if old else original_sdc + new + "\n"
        dest = work/name
        dest.mkdir(parents=True)
        (dest/"design.sdc").write_text(changed)
        shutil.copyfile(folder/"mapped.v", dest/"mapped.v")
        results[name] = {}
        for corner in CORNERS:
            shutil.copyfile(libs/(LIBRARY_PREFIX+corner+".lib"), dest/"view.lib")
            script = corner+".tcl"
            shutil.copyfile(folder/script, dest/script)
            log = subprocess.check_output(["sta", "-no_init", "-no_splash", "-exit", script],
                                          cwd=dest, stderr=subprocess.STDOUT, text=True, timeout=90)
            (dest/(corner+".log")).write_text(log)
            actual = observed(log)
            require(not re.search(r"^(Warning|Error):", log, re.M) and not actual["violations"], name)
            six, twelve = [(dest/(key+".sdc")).rename(dest/f"{corner}.{key}.sdc").read_text()
                           for key in ("effective", "precise")]
            baseline = (folder/(corner+".log")).read_text()
            same_six = six == (folder/(corner+".sdc")).read_text()
            same_twelve = twelve == (folder/(corner+".precise.sdc")).read_text()
            args = (log, six, report, corner, report["views"][corner]["token"], twelve)
            before = check(original, args)
            blind = name in ("data", "reset", "output", "phase")
            require(before == (None if blind else code), (name, corner, before))
            require(same_six == (blind or name.startswith("sub_") or not code)
                    and same_twelve == (not code), (name, corner, same_six, same_twelve))
            after = check(candidate, args)
            require(after == code, (name, corner, after))
            base_times, times = path_times(baseline), path_times(log)
            common = base_times.keys() & times.keys()
            changed_times = sum(base_times[key] != times[key] for key in common)
            if name == "same_count":
                require(len(common) == 118 and actual["measured"] == 120 and not changed_times,
                        "waiver swap must drop two observations and reinstate two")
            else:
                require(len(common) == actual["measured"] == 124, "path inventory changed")
            if name in ("same_float", "no_connection", "phase"):
                require(log == baseline, f"{name} should not change measurements")
            elif not reviewed:
                require(changed_times, f"{name} must alter raw time observations")
            results[name][corner] = dict(same_six=same_six, same_twelve=same_twelve,
                                          old=before, new=after, changed_seconds_rows=changed_times,
                                          observed=actual["measured"], common=len(common))
    return results

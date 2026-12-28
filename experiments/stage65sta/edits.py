"""Re-run the unmodified OpenSTA queries after cutting a real restart path."""

from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARY_PREFIX
from ..stage57sta.reference import CORNERS, digest, fingerprint, require
from ..stage61faults.__main__ import constraints, run_view
from .paths import fence


def observations(text):
    rows = re.findall(r"^CHECK (.+)\n(?:OBSERVED .+\nPATH_SECONDS (.+)|MISSING)$", text, re.M)
    require(len(rows) == len(dict(rows)) == 402, "missing or duplicate query")
    return {key: value for key, value in rows if value}


def exercise(folder, libs, report, cells):
    reviewed = report["relation"]["kind"] == "asynchronous"
    sdc = (folder/"design.sdc").read_text()
    request, retry, *_ = map(cells.get, fence("tx"))
    meta, second = (cells[label] for label in fence("rx")[3:5])

    def cut(a, b):
        start = f"get_pins {a}/CLK" if a != "tx_restart" else "get_ports tx_restart"
        return f"set_false_path -from [{start}] -to [get_pins {b}/D]"

    def paths(a, b):
        start = a+"/Q" if a != "tx_restart" else a
        return {f"{start} {b}/D {mode}" for mode in ("min", "max")}

    if reviewed:
        source = cut(request, meta)
        require(sdc.count(source) == 1, source)
        edited = sdc.replace(source, cut(meta, second))
        lost, restored = paths(meta, second), paths(request, meta)
    else:
        edited = sdc + "\n" + cut("tx_restart", retry) + "\n"
        lost, restored = paths("tx_restart", retry), set()
    result = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copyfile(folder/"mapped.v", work/"mapped.v")
        for corner in CORNERS:
            script = corner+".tcl"
            shutil.copyfile(folder/script, work/script)
            shutil.copyfile(libs/(LIBRARY_PREFIX+corner+".lib"), work/"view.lib")
            require(digest(work/"view.lib") == report["liberty"][corner], "wrong Liberty file")
            ref, original, _ = run_view(work, corner, report, sdc, None)
            require(ref == (folder/(corner+".log")).read_text(), "changed baseline")
            log, effective, _ = run_view(work, corner, report, edited, "E_COVERAGE")
            before, after = observations(ref), observations(log)
            require(len(before) == report["views"][corner]["observed"]
                    and before.keys()-after.keys() == lost and after.keys()-before.keys() == restored
                    and all(before[k] == after[k] for k in before.keys() & after.keys()),
                    "wrong paths after exception edit")
            a, b = constraints(original), constraints(effective)
            require(sum((b-a).values()) == 1 and sum((a-b).values()) == int(reviewed),
                    "changed unrelated constraints")
            result[corner] = dict(before=len(before), after=len(after), lost=sorted(lost), restored=sorted(restored),
                                  observations_sha256=fingerprint(after), error="E_COVERAGE")
    return result

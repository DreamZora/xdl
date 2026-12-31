"""Check the sealed edits, affected lines, first discrepancy and negative controls."""

import json
import re
import shutil
import subprocess

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from ..syntax.verify_rtl import run
from . import HERE, command, packet, public
from .collect import changes
from .grade import WIDTHS, arithmetic, beacon, exercise, queue


def scope(case, folder):
    def unrelated(path):
        source = path.read_bytes()
        if case == "A":
            # Keep the structure and both base connections.
            return re.sub(rb"(?:backup|fallback) = \w+", b"fallback = *",
                          source.replace(b"backup", b"fallback"))
        if case == "B":
            return re.sub(rb"(next stamp|drive tagged) = .+", rb"\1 = *", source)
        if case == "C":
            return source.partition(b"{")[0]
        source = source.replace(b"clear_line", b"trip_clear")
        source = re.sub(rb"reset trip_clear relative rising\(clk\) min \d+ps max \d+ps",
                        b"reset trip_clear relative rising(clk) min * max *", source)
        if path.name == "night.xumt":
            source = re.sub(rb"output alarm relative rising\(clk\) min -\d+ps",
                            b"output alarm relative rising(clk) min *", source)
        return source

    return sorted(p.name for p in (HERE/case).glob("*.xum*")
                  if unrelated(p) != unrelated(folder/p.name))


def sealed(case):
    folder = HERE/"answers"/case/"first"
    capture = json.loads((folder/"capture.json").read_text())
    grade = json.loads((folder/"grade.json").read_text())
    require(capture["case"] == case and capture["compiler"] == grade["compiler"], case)
    require(capture["changes"] == changes(case, folder) and not scope(case, folder), "scope")
    if case == "A":
        for path in folder.glob("*.xum"):
            require(path.read_text().count("fallback") == 2 and "backup" not in path.read_text(),
                    "incomplete port rename")
    require(grade["answers"] == {p.name: digest(p) for p in folder.glob("*.xum*")}, "snapshot changed")
    require(capture["diagnostic"] is None and not capture["repair"] and not capture["timeout"]
            and capture["elapsed_ns"] == capture["finished"] - capture["started"]
            and 0 < capture["elapsed_ns"] <= 300*10**9
            and capture["finished"] + capture["public_ns"] <= grade["grading_started"]
            < grade["grading_finished"] == capture["started"] + grade["first_verified_ns"],
            "capture or first verification times inconsistent")
    return folder, grade


FAULTS = {
    "A": ("Thermal.xum", "fallback = mirror", "fallback = live"),
    "B": ("Dispatch.xum", "push ? mark : stamp", "present ? mark : stamp"),
    "C": ("Midpoint.xum", "bit_at(total, 1)", "bit_at(total, 0)"),
    "D": ("night.xumt", "625ps", "620ps"),
}


def fault(case, answer, folder):
    folder.mkdir()
    for file in answer.glob("*.xum*"):
        shutil.copyfile(file, folder/file.name)
    name, assignment, replacement = FAULTS[case]
    target = folder/name
    original = target.read_text()
    require(original.count(assignment) == 1, f"missing mutation site {case}")
    target.write_text(original.replace(assignment, replacement))


def expected(case, mode):
    previous = None
    rows = queue(mode) if case == "B" else beacon("trip_clear") if case == "D" else arithmetic(case, mode)
    for stimuli, values in rows:
        record = dict(inputs=stimuli, expect=values)
        if previous is not None and case in ("B", "D"):
            before = previous.copy()
            if case == "B":
                before["space"] = int(not before["valid"] or stimuli["consume"])
            record["before"] = before
        yield json.dumps(record, sort_keys=True) + "\n"
        previous = values


def diagnose(compiler, case, work, mode, data):
    cmd = command(compiler, case, mode)
    if case == "D" and data["wrong"]:
        doc = json.loads(run(work, *cmd, "--emit", "timing"))
        row, = [b for b in doc["io_budgets"] if b.get("reset")]
        source, = row["sources"]
        require(row["active_high"] and source["file"] == mode+".xumt"
                and (source["line"], source["column"]) == (3, 5), row)
        return dict(source=source, wrong=data["wrong"])
    (work/"expect.jsonl").write_text("".join(expected(case, mode)))
    check = subprocess.run([*cmd, "--sim", "expect.jsonl", "--batch-size", "37"],
                           cwd=work, text=True, capture_output=True, timeout=30)
    if not data["first"]:
        require(check.returncode == 0 and json.loads(check.stdout.splitlines()[-1])["checked"]
                == data["samples"], check.stderr)
        return None
    reason = f"E_MISMATCH: sample {data['first']} phase=after signal="
    require(check.returncode != 0 and reason in check.stderr, check.stderr)
    return check.stderr.strip()


def replay(compiler, case, root):
    answer, grade = sealed(case)
    packet(case, root)
    packet_dir = root/case
    fault(case, answer, root/"mutated")
    rounds = {}
    for label, source in (("original", HERE/case), ("first", answer), ("fault", root/"mutated")):
        for file in source.glob("*.xum*"):
            shutil.copyfile(file, packet_dir/file.name)
        error = public(compiler, case, packet_dir)
        require(error is None, error)
        result = exercise(compiler, case, packet_dir, root/label)
        require(result["passed"] == (label == "first"), (label, case))
        if label == "first":
            require(result == grade["result"], "first independent grading changed")
        configs = result["configurations"]
        for mode in WIDTHS[case]:
            row = configs[str(mode)]
            row["failure"] = diagnose(compiler, case, root/label/str(mode), mode, row)
            if case == "D":
                require(row["registers"] == 1, "changed alarm state")
            if case in ("A", "C"):
                require(not row["registers"], "unexpected state")
        rounds[label] = configs
    if case == "D":
        # Normalize the pin rename. Tightening a budget changes no hardware.
        rtl = {(root/label/mode/"dut.v").read_text().replace("clear_line", "trip_clear")
               for label in rounds for mode in WIDTHS[case]}
        require(len(rtl) == 1, "hardware changed between constraints")
    return rounds

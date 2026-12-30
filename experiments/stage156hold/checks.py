"""Score unedited and frozen designs; use unsaved replacements only in temporary copies."""
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from experiments.stage96.runner import EMIT, equal, session
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage124.hold.checks import hardware, registers
from .oracle import HERE, TASKS, pins, request, rows, sources


def place(work, task, root):
    for name in sources(task):
        original = HERE/task/name
        replacement = root/name
        copyfile(replacement if replacement.is_file() else original, work/name)


def check_state(artifacts, task, w, upgraded):
    regs = registers(artifacts)
    paths = artifacts["netmap"]["paths"]
    if task == "hub":
        equal(regs, {f"hub.tx_{side}.saved": w+2 for side in ("a", "b")}, task)
        equal(set(paths), {"hub", "hub.tx_a", "hub.tx_b", "hub.rx_a", "hub.rx_b", "hub.audit"}, task)
    else:
        for site, width in (("left", w), ("right", w), ("detector", w+1)):
            equal(regs.pop(f"press.{site}.sample"), width, site)
        equal(sum(regs.values()), w if upgraded else 0, task)
        if upgraded:
            equal(all(name.startswith("press.right.") for name in regs), True, task)
            equal(paths["press.left"] != paths["press.right"], True, "selective specialization")
    return registers(artifacts)


def compare(lhs, rhs, where):
    for key in ("ok", "trace", "artifacts"):
        equal(lhs[key] == rhs[key], True, (where, key))


def run_case(exe, task, root, w, *, upgraded, mapped, orc):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        place(work, task, HERE/task)
        stimuli = rows(task, w, upgraded)
        write_rows(work, stimuli, "score.jsonl")
        write_rows(work, rows(task, w, False), "start.jsonl")
        req = dict(request(task, w), sim="score.jsonl", emit=EMIT)
        start = dict(req, sim="start.jsonl")
        overlays = {str(work/name): (root/name).read_text() for name in sources(task)
                    if (root/name).is_file() and (root/name).read_bytes() != (work/name).read_bytes()}
        first, edited, undo = session(work, exe, [start, dict(req, overlays=overlays), start])
        compare(first, undo, "rollback")
        equal(first["trace"] == expected(rows(task, w, False)), True, "old snapshots")
        equal(edited["ok"], True, edited.get("diagnostic"))
        equal(edited["trace"] == expected(stimuli), True, task)
        place(work, task, root)
        cold, = session(work, exe, [req])
        compare(edited, cold, "cold")
        state = check_state(cold["artifacts"], task, w, upgraded)
        if orc:
            jit, = session(work, exe, [dict(req, engine="orc")])
            oracle = expected(stimuli)
            oracle[-1]["engine"] = "orc"
            equal(jit["trace"] == oracle, True, (task, "ORC"))
        result = dict(edited=sorted(Path(f).name for f in overlays), registers=state,
                      rebuilt=edited["rebuilt"], reused=edited["reused"])
        if mapped:
            result["hardware"] = hardware(work, exe, req, *pins(task, w), stimuli, sum(state.values()))
        return result


def score(exe, task, root, *, upgraded=True, mapped=True, orc=False):
    return {str(w): run_case(exe, task, root, w, upgraded=upgraded, mapped=mapped, orc=orc)
            for w in TASKS[task][1]}

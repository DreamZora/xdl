"""The allocation is independent of author order, answer content and outcomes."""
import json
from random import Random
import re

from .transport import check_files, unique

ARMS = ("explicit", "assisted")
KINDS = dict(zip(
    ("D1", "D2", "D3", "D4", "D5", "D6", "P1", "P2", "P3", "P4", "P5", "P6"),
    ("new", "new", "add", "fix", "fix", "refactor", "new", "add", "add", "fix", "refactor", "refactor"),
    strict=True,
))


def assignments():
    rng = Random(196)
    jobs = {}
    for repetition in range(1, 4):
        order = list(KINDS)
        rng.shuffle(order)
        for i, task in enumerate(order):
            for arm in (ARMS if (i + repetition) % 2 else reversed(ARMS)):
                key = f"{len(jobs) + 1:03}"
                jobs[key] = dict(id=key, task=task, kind=KINDS[task], repetition=repetition,
                                 arm=arm, direction="F96" if task.startswith("D") else "F97")
    return jobs


def packets(raw):
    data = json.loads(raw, object_pairs_hook=unique)
    if (not all(re.fullmatch("[0-9a-f]{64}", data[k]) for k in ("revision", "candidate"))
            or type(data["prepare"]) is not int or data["prepare"] <= 0):
        raise ValueError("invalid preflight identity")
    common, contexts = {}, {}
    for job, slot in zip(data["packets"], assignments().values(), strict=True):
        task = slot["task"]
        if any(job[key] != value for key, value in slot.items()):
            raise ValueError(f"wrong dispatch order or assignment: {slot['id']}")
        info = {k: job[k] for k in ("start", "prompt", "public", "inputs", "extra")}
        if common.setdefault(task, info) != info:
            raise ValueError(f"unequal public material: {task}")
        if slot["arm"] == "assisted":
            if not job["context"] or contexts.setdefault(task, job["context"]) != job["context"]:
                raise ValueError(f"missing or inconsistent assistance: {task}")
        elif job["context"] != "":
            raise ValueError("assistance sent to explicit arm")
        check_files(job["start"])
        names = [*job["start"], *job["extra"], *data["references"], "public"]
        if len(set(names)) != len(names):
            raise ValueError(f"ambiguous supplement name: {task}")
    return data


def check_tools(tools, required):
    if not isinstance(tools, list) or (required and not tools):
        raise ValueError("missing tool observations")
    for entry in tools:
        for field in ("wait_ns", "raw"):
            if type(entry[field]) is not int or entry[field] < 0:
                raise ValueError(f"invalid {field}")


def check_case(case):
    for field in ("scope", "syntax", "compiled", "ok"):
        if type(case[field]) is not bool and not (field == "syntax" and case[field] is None):
            raise ValueError(f"invalid {field} observation")
    if case["ok"] and (not case["scope"] or not case["compiled"] or case["syntax"] is False):
        raise ValueError("accepted an incomplete check")
    failures = case["failures"]
    if (not isinstance(case["error"], str) or not isinstance(failures, list)
            or any(not isinstance(f, str) or not f for f in failures)
            or bool(case["error"]) == case["ok"] or bool(failures) == case["ok"]):
        raise ValueError("missing or inconsistent fault IDs or public error")
    check_tools(case["tools"], case["compiled"])


def check_score(score):
    cases = score["independent"]["cases"]
    if len(cases) != 2 or score["independent"]["ok"] != all(case["ok"] for case in cases):
        raise ValueError("incorrect hidden verdict")
    for case in [score["public"], *cases]:
        check_case(case)
        if case["scope"] != score["scope"]:
            raise ValueError("edit boundary varies with test inputs")

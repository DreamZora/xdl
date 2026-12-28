"""Map historical decisions to required evidence. No execution result is implied."""
from pathlib import Path
import re

DOCS = Path(__file__).resolve().parents[2] / "docs"
GROUPS = {
    "构建": "build", "系统": "systems", "迁移": "mig",
    "工程": "projects", "对照": "legacy", "测量": "rcperf",
}
# Keep the reverse index independent of the human-facing rows. An edit which
# drops e.g. the scheduling counterexample must fail even if all 53 IDs remain.
REQUIRED = {
    "build": "45 50",
    "systems": ("01 02 03 04 05 06 08 09 10 11 12 13 15 16 17 18 19 21 22 "
                "29 30 31 32 33 34 35 36 38 39 40 41 42 43 44 45 46 50"),
    "mig": "02 07 12 14 15 16 18 19 20 21 23 25 26 28 30 31 33 34 35 36 37 46 47 48 49 51",
    "projects": ("01 02 04 05 06 10 11 14 17 19 22 25 26 27 28 "
                 "29 30 32 37 38 40 42 43 44 46 48 49 51 53"),
    "legacy": "07 18 20 24 27 47 52",
    "rcperf": "18 24 27 52",
}
ADDITIONS = {
    "F47": "库修正", "F48": "输出保护", "F49": "调度限定", "F50": "汇总修正",
    "F51": "单工程修正", "F52": "测量修正", "F53": "显式实现",
}


def rows(text, columns):
    for line in text.splitlines():
        if line.startswith("| F"):
            fields = [s.strip() for s in line.split("|")]
            if len(fields) != columns + 2 or fields[0] or fields[-1] or not all(fields[1:-1]):
                raise ValueError(f"incomplete feedback row: {line}")
            yield fields[1:-1]


def predecessors():
    decisions = {}
    for key, state, _ in rows((DOCS / "feedback-rc1.md").read_text(), 3):
        if key in decisions or state not in {"限定", "修复", "保留"}:
            raise ValueError(f"invalid RC1 decision: {key}")
        decisions[key] = state
    if set(decisions) != {f"F{n:02d}" for n in range(1, 47)}:
        raise ValueError("RC1 inventory")
    stages = {}
    for items, stage, _ in rows((DOCS / "feedback-78.md").read_text(), 3):
        for key in items.split():
            if key in stages:
                raise ValueError(f"duplicate stage: {key}")
            stages[key] = int(stage)
    if set(stages) != {f"F{n:02d}" for n in range(1, 51)}:
        raise ValueError("stage 78 inventory")
    original = (DOCS / "language-feedback.md").read_text()
    handoff = (DOCS / "feedback-82.md").read_text()
    for key in ADDITIONS:
        if len(re.findall(r"^## " + key + " ", original, re.M)) != 1:
            raise ValueError(f"missing or ambiguous original: {key}")
        if key not in stages:
            if len(re.findall(r"^\| \[" + key + r"\].*\| 83 ", handoff, re.M)) != 1:
                raise ValueError(f"missing or ambiguous handoff: {key}")
            stages[key] = 83
    return decisions | ADDITIONS, stages


def check(text):
    history, stages = predecessors()
    result = {}
    for key, state, names, criterion, reopen in rows(text, 5):
        if key in result or history.get(key) != state:
            raise ValueError(f"unexpected feedback or historical decision: {key}")
        groups = [GROUPS.get(name) for name in names.split()]
        expected = {group for group, items in REQUIRED.items() if key[1:] in items.split()}
        if not expected or set(groups) != expected or len(groups) != len(expected):
            raise ValueError(f"wrong evidence groups: {key}")
        result[key] = dict(history=state, stage=stages[key], groups=groups,
                           criterion=criterion, reopen=reopen)
    if result.keys() != history.keys():
        raise ValueError("missing feedback")
    return result


def audit():
    return check((DOCS / "feedback-83.md").read_text())

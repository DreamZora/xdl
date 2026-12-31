"""Tie both edit runs to the CLI builds and recheck the shared edit history."""

import argparse
import json
from pathlib import Path

from ..legacy_release import source as original
from . import interactive, long_session, summary_2a


def compare(short, extended):
    if len(short) != 151 or len(extended) != 1001:
        raise ValueError("expected the initial build followed by 150 and 1000 edits")
    for a, b in zip(short, extended):
        for key in ("snapshot_sha256", "response_sha256"):
            if a[key] != b[key]:
                raise ValueError(f"edit {a['step']}: different {key} in repeat run")


def report(root):
    def meta(name):
        return json.loads((root / f"{name}.json").read_text())

    summary_2a.validate(root)
    cli = meta("interactive-repeat")
    runs = []
    for name, length in (("long-session", 150), ("long-repeat", 1000)):
        run = meta(name)
        if (run["compiler"] != cli["candidate"]
                or any(run[key] != cli[key] for key in ("cpus", "kernel", "python"))):
            raise ValueError(f"{name}: different candidate or environment")
        print(f"### 连续编辑 {length} 次\n")
        data = long_session.validate(root / f"{name}.csv")
        runs.append(data)
        long_session.print_summary(data)
        print()
    compare(*runs)
    print("两次采集的初次构建与前 150 次编辑，输入及响应摘要逐步一致。")
    for name, label in (("before", "修复前"), ("interactive-repeat", "最终候选")):
        pair = meta(name)
        if (any(pair[key] != cli[key] for key in ("baseline", "cpus", "kernel", "python", "rounds"))
                or (name == "before" and pair["candidate"] == cli["candidate"])):
            raise ValueError(f"{name}: inconsistent CLI comparison")
        print(f"\n### {label}与 7d.2d 对照\n")
        interactive.summarize(root / f"{name}.csv", source=original)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    report(parser.parse_args().root)

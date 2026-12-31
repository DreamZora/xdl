"""Standalone assignment client. Run with python3 check.py start, first, final or no argument."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent


def main():
    action = sys.argv[1] if len(sys.argv) == 2 else "check"
    log = ROOT/"session.jsonl"
    history = [json.loads(s) for s in log.read_text().splitlines()] if log.exists() else []
    args = json.loads((ROOT/"command.json").read_text())
    files = [name for name in args if name.endswith(".xum")]
    now = time.time_ns()
    events = [r["action"] for r in history]
    if (not events) != (action == "start") or "final" in events:
        raise SystemExit("请先开始任务。开始或交终稿后不能重置记录。")
    if action in ("first", "final"):
        if (action == "first") == ("first" in events):
            raise SystemExit("请依次提交首稿和终稿。")
        (ROOT/action).mkdir()
        for name in files:
            shutil.copyfile(ROOT/name, ROOT/action/name)
        output = "已冻结 "+action
    elif action == "start":
        output = (ROOT/"task.txt").read_text() + (ROOT/"feedback.txt").read_text()
    elif action == "check":
        used = events[events.index("first"):] if "first" in events else events
        if used.count("check") >= (1 if "first" in events else 3):
            raise SystemExit("本轮公开检查次数已用完。")
        result = subprocess.run([ROOT/"xumi", *args, "--sim", "public.jsonl"], cwd=ROOT,
                                text=True, capture_output=True, timeout=15)
        output = result.stderr.strip() if result.returncode else "公开检查通过"
    else:
        raise SystemExit("支持 start、first、final 或无参数公开检查。")
    end = time.time_ns()
    record = dict(action=action, start_ns=now, end_ns=end, output=output if action=="check" else None)
    with log.open("a") as f:
        f.write(json.dumps(record, ensure_ascii=False)+"\n")
    print(output)


if __name__ == "__main__":
    main()

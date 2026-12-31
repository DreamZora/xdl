"""Host instrumentation copied into each one-person packet. No hidden data or grading."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
from time import monotonic_ns, time_ns

START = Path("origin")
DRAFT = Path("draft")
RECORD = Path("attempts.json")


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def design(spec, prefix, root=Path()):
    top = prefix / spec["top"]
    args = [str(top)]
    for source in sorted((root / prefix).glob("*.xum")):
        if source.name != top.name:
            args.extend(["--lib", str(prefix / source.name)])
    return args


class Trial:
    def __init__(self, spec, plan):
        self.spec = spec
        self.plan = plan
        self.commands = []
        self.source_bytes = self.repeated_bytes = 0
        self.seen = json.loads(Path("lines.json").read_text()) if Path("lines.json").exists() else {}
        test, = plan["tests"]
        self.sim = ["--events" if "events" in test else "--sim", "public.jsonl"]
        self.review = ["assist", *design(spec, START), "--review", "review.json",
                       "--compact", "--limit", "64", "--path", spec["path"]]

    def numbered(self, name, rows):
        output = [f"--- {name} ---\n"]
        for number, text in rows:
            line = f"{number}: {text}\n"
            size = len(line.encode())
            self.source_bytes += size
            previous = self.seen.setdefault(f"{name}:{number}", [])
            if text in previous:
                self.repeated_bytes += size
            else:
                previous.append(text)
            output.append(line)
        return "".join(output)

    def source_text(self, path):
        return self.numbered(path.name, enumerate(path.read_text().splitlines(), 1))

    def call(self, command):
        start = monotonic_ns()
        result = subprocess.run([self.spec["compiler"], *command],
                                capture_output=True, timeout=60)
        self.commands.append(dict(op=command[0], wait_ns=monotonic_ns() - start,
                                  raw=len(result.stdout) + len(result.stderr),
                                  exit=result.returncode))
        return result

    def opening(self):
        files = sorted(START.glob("*.xum"))
        heading = [Path("task.md").read_text(), "公开约束：" + encode(self.plan),
                   "接线：" + encode(json.loads(Path("wiring.json").read_text())),
                   "文件：" + " ".join(x.name for x in files),
                   "只可改 draft/ 下：" + " ".join(self.spec["edit"])]
        if self.spec["arm"] == "plain":
            result = self.call([*design(self.spec, START), *self.sim])
            heading.append(result.stderr.decode().strip() if result.returncode
                           else result.stdout.decode().splitlines()[-1])
            heading.extend(self.source_text(path) for path in files)
        else:
            result = self.call(self.review)
            result.check_returncode()
            Path("snapshot.json").write_bytes(result.stdout)
            context = json.loads(result.stdout)["review"]["context"]
            heading.append(encode({k: context[k] for k in ("first", "roots", "truncated")}))
            heading.extend(self.numbered(Path(name).name, lines) for name, lines in context["lines"].items())
            heading.append("可用 more signals 或 more history 查看当前快照依赖或采样历史。")
        return "\n".join(heading)

    def ordinary(self):
        new = design(self.spec, DRAFT)
        old = design(self.spec, START)
        run = self.call([*new, *self.sim])
        if run.returncode and b"E_MISMATCH" not in run.stderr:
            return False, run.stderr.decode()
        wire = self.call(["wiring", "check", "wiring.json", *new])
        diff = self.call(["diff", old[0], new[0], "--json", "--old", *old[1:], "--new", *new[1:]])
        diff.check_returncode()
        numbers = json.loads(diff.stdout)["new"]["metrics"]
        limits = self.plan["limits"]
        status = dict(sim=run.stderr.decode().strip() if run.returncode else "passed",
                      wiring=wire.stderr.decode().strip() if wire.returncode else "matched",
                      metrics={k: numbers[k] for k in limits})
        accepted = not run.returncode and not wire.returncode and all(numbers[k] <= v for k, v in limits.items())
        return accepted, encode(status)

    def assisted(self):
        args = [*self.review, "--baseline", "snapshot.json", "--full"]
        for name in self.spec["edit"]:
            args.extend(["--replace", f"origin/{name}=draft/{name}"])
        result = self.call(args)
        data = json.loads(result.stdout)
        if result.returncode == 2:
            return False, encode(data["diagnostic"])
        reply = data["review"]
        if (reply["selection"]["scope"] != "full"
                or (result.returncode == 0) != (reply["status"] == "checked")):
            raise RuntimeError("inconclusive review")
        wiring = reply["wiring"]
        status = dict(tests=reply["tests"], wiring=wiring.get("diagnostic", wiring["status"]),
                      budget=reply["budget"])
        return result.returncode == 0, encode(status)


def record():
    action, *files = sys.argv[1:]
    if action == "open":
        state = dict(start_ns=monotonic_ns(), utc_ns=time_ns(), events=[])
        with RECORD.open("x") as f:
            json.dump(state, f)
    else:
        state = json.loads(RECORD.read_text())
    elapsed = monotonic_ns() - state["start_ns"]
    if elapsed > 900_000_000_000 or state.get("closed"):
        raise SystemExit("本次会话已结束")
    spec = json.loads(Path("assignment.json").read_text())
    trial = Trial(spec, json.loads(Path("review.json").read_text()))
    event = dict(action=action, at_ns=elapsed, tools=trial.commands)
    if action == "open":
        message = trial.opening()
        if "skill" in spec:
            skill = (Path(spec["skill"]) / "SKILL.md").read_text()
            event["skill_bytes"] = len(skill.encode())
            message = skill + "\n\n" + message
    elif action == "read" and "skill" in spec and files:
        root = Path(spec["skill"]).resolve()
        materials = []
        for name in files:
            item = (root / name).resolve(strict=True)
            if not any(item.is_relative_to(root / part) for part in ("references", "assets")):
                raise SystemExit("only references and examples in the assigned skill are available")
            materials.append(item.read_text())
        event["files"] = files
        message = "\n".join(materials)
    elif action == "more":
        event["files"] = files
        if spec["arm"] == "review" and files in (["signals"], ["history"]):
            context = json.loads(Path("snapshot.json").read_text())["review"]["context"]
            message = encode(context[files[0]])
        else:
            names = {name.name for name in START.glob("*.xum")}
            if not files or not set(files) <= names | {"public.jsonl"}:
                raise SystemExit("请用 more 文件名.xum ... 或 more public.jsonl")
            message = "".join(Path(name).read_text() if name == "public.jsonl"
                              else trial.source_text(DRAFT / name) for name in files)
    elif action == "explain" and len(files) == 1:
        event["topic"] = files[0]
        output = trial.call(["explain", files[0]])
        message = (output.stdout + output.stderr).decode()
    elif action == "submit":
        number = 1 + sum(e["action"] == "submit" for e in state["events"])
        if sorted(x.name for x in START.iterdir()) != sorted(x.name for x in DRAFT.iterdir()):
            raise SystemExit("不得新增或删除文件")
        for path in DRAFT.iterdir():
            if path.is_symlink() or not path.is_file():
                raise SystemExit("只允许普通文件")
            if path.name not in spec["edit"] and path.read_bytes() != (START / path.name).read_bytes():
                raise SystemExit(f"不得修改 {path.name}")
        saved = Path(str(number))
        saved.mkdir()
        for name in spec["edit"]:
            shutil.copyfile(DRAFT / name, saved / name)
        passed, detail = trial.ordinary() if spec["arm"] == "plain" else trial.assisted()
        event.update(number=number, passed=passed, detail=detail)
        state["closed"] = passed or number == 3
        message = ("通过，停止作答" if passed else "未通过，已收卷" if state["closed"]
                   else "未通过，请修正") + "\n" + detail
    else:
        raise SystemExit("open | more FILE... | explain TOPIC | submit")
    if action in ("open", "more"):
        Path("lines.json").write_text(encode(trial.seen))
        event.update(source=trial.source_bytes, repeated=trial.repeated_bytes)
    event.update(visible=len(message.encode()) + 1, end_ns=monotonic_ns() - state["start_ns"])
    state["events"].append(event)
    RECORD.write_text(encode(state))
    if action == "submit":
        # Send only a packet/draft number and start time. The independent scorer has no
        # return channel; revisions depend solely on the public checks.
        with os.fdopen(os.open(spec["collector"], os.O_WRONLY | os.O_NONBLOCK), "w") as pipe:
            print(Path.cwd().name, event["number"], state["start_ns"], file=pipe)
    print(message)


if __name__ == "__main__":
    record()

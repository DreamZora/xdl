"""Prepare the independent task set, or grade a bounded batch on GitHub Actions."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import platform
from random import Random
import re
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns
import traceback

from ..evidence import snapshot
from ..evidence_output import new_report, save_report
from . import add, fix, hardware, host, new, refactor, report, transport
from .assessment import assess, changes, relay, write_files


BASE = "2006bbf611ee7723cc9726d88fe56b2218eee9e78e02ef5fb9eb57fb9b7be6ef"
SKILL = Path(".agents/skills/xumi")
LAYERS = ("start", "solution", "mutant")
TARGETS = {"sv", "v", "rtlil", "gates"}


def tasks():
    return {t.name: t for group in (new, add, fix, refactor) for t in group.tasks()}


def assignments(tasks):
    rng = Random(183)
    schedule = {}
    for repetition in range(1, 4):
        order = list(tasks)
        rng.shuffle(order)
        for i, task in enumerate(order):
            arms = report.ARMS if (i + repetition) % 2 else reversed(report.ARMS)
            for arm in arms:
                key = f"{len(schedule) + 1:03}"
                schedule[key] = dict(id=key, task=task, repetition=repetition, arm=arm)
    return schedule


def encode(rows):
    return "".join(host.encode(row) + "\n" for row in rows)


def metadata(exe):
    def version(tool, flag):
        return subprocess.check_output([tool, flag], text=True, stderr=subprocess.STDOUT,
                                       timeout=20).splitlines()[0]

    return dict(skill_revision=BASE, platform=platform.platform(), python=platform.python_version(),
                xumi=version(exe, "--version"), yosys=version("yosys", "-V"),
                iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"),
                rustc=version("rustc", "--version"), bwrap=version("bwrap", "--version"))


def common(exe, preflight):
    """Validate exactly the historical skill and current CLI examples sent to both arms."""
    log = preflight["common_tools"] = []
    with snapshot(BASE, SKILL) as root:
        skill = root / SKILL
        run = hardware.run(log, "skill",
                           ["sh", skill / "scripts/check-examples.sh", exe, hardware.ROOT / "stdlib"])
        preflight["examples"] = run.stdout.decode()
        text = (skill / "SKILL.md").read_text()
        refs = {path.name: path.read_text() for path in sorted((skill / "references").glob("*.md"))}
        refs["blink.xum"] = (skill / "assets/blink/blink.xum").read_text()
    with TemporaryDirectory() as tmp:
        args = [*hardware.native(exe, Path(tmp)), "explain"]
        index = hardware.run(log, "explain", [*args, "--help"]).stdout.decode()
        topics = {"--help": index, "-h": index}
        for line in index.splitlines():
            if match := re.match(r"^  (\w+)\s+", line):
                name = match[1]
                source = hardware.run(log, "explain:" + name, [*args, name]).stdout.decode()
                topics[name] = source
                if aliases := re.search(r" \[([^\]]+)\]$", line):
                    for alias in aliases[1].split(", "):
                        topics[alias] = source
        if not {"sync", "syntax", "unpack", "bit_at"}.issubset(topics):
            raise ValueError("incomplete explain index")
    return text, refs, topics


def context(exe, task, evidence, topics):
    """Ask only about the starter. Never mount a solution or a hidden vector."""
    log = evidence["context_tools"] = []
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        box = hardware.native(exe, work, typed=task.typed)
        extra = dict(task.target)
        write_files(work, task.start | extra)
        args = [*box, "assist", "top.xum", "--context"]
        if task.typed:
            extra.update(relay(log, box, work))
            args.extend(["--library-root", "/stdlib"])
        for name in sorted(task.start | extra):
            if name != "top.xum" and name.endswith(".xum"):
                args.extend(["--lib", name])
        data = json.loads(hardware.run(log, "context", args).stdout)["context"]
    instances = data["instances"]
    if len(instances) < 2 or instances[0]["path"] != "top":
        raise ValueError("missing top or leaf instance")
    lines = ["当前实例、定义与实际参数："]
    for site in instances:
        call = site["call"]
        location = f' at {call["file"]}:{call["line"]}' if call else ""
        values = site["parameters"] | {name: layout["name"] for name, layout in site.get("type_parameters", {}).items()}
        lines.append(f'{site["path"]} → {site["definition"]} {host.encode(values)}{location}')
    example = data["example"]
    topic = example["topic"]
    if example["source"] != topics[topic]:
        raise ValueError("example does not match the active compiler")
    lines += [f"当前构建示例（explain {topic}）：", example["source"]]
    return "\n".join(lines), extra


def disagreement(case):
    """A compiled negative witness must fail for the same edge in all consumers."""
    if case["native_behavior"] or case["rtl_behavior"] or case["net_behavior"]:
        return False
    hit = re.search(r"sample (\d+) phase=(before|after) signal=", case["error"])
    return bool(hit and all(
        observation[key].startswith(f"FAIL {hit[1]} {hit[2]} ")
        for observation in case["hardware"].values() for key in ("rtl", "net")
    ))


def validate(task, rows):
    for layer in LAYERS:
        result = rows[layer]
        cases = result["public"]["cases"] + result["independent"]["cases"]
        if not result["scope"] or len(cases) != 3:
            raise ValueError(f"{layer}: missing or out-of-scope draft")
        if any(not c["compiled"] or c["hardware"].keys() != TARGETS for c in cases):
            raise ValueError(f"{layer}: incomplete hardware coverage")
        if any(info["reused"] != (i > 0) for i, case in enumerate(cases)
               for info in case["hardware"].values()):
            raise ValueError(f"{layer}: wrong artifact reuse")
        if layer == "start":
            if result["public"]["ok"]:
                raise ValueError("starter already passes")
            if task.kind == "refactor":
                if not all(c["behavior"] and c["wiring"] and not c["budget"] for c in cases):
                    raise ValueError("refactoring starter must fail only the register budget")
            elif not disagreement(cases[0]):
                raise ValueError("missing public behavioral witness")
        elif layer == "solution":
            if not (result["public"]["ok"] and result["independent"]["ok"]):
                raise ValueError("reference solution rejected")
            if len({name.split(":")[0] for name in result["changed"]}) < 2:
                raise ValueError("expected changes in at least two files")
        elif (not result["public"]["ok"] or result["independent"]["ok"]
              or not any(disagreement(c) for c in cases[1:])):
            raise ValueError("mutant must pass publicly and fail a hidden edge")
    # Ensure a valid hardware answer with an extra change still fails at the scope gate.
    try:
        changes(task, task.solution | {"top.xum": task.solution["top.xum"] + "\n"})
    except hardware.Rejected:
        rows["denied_extra_edit"] = True
    else:
        raise ValueError("out-of-scope draft accepted")


def material(exe, task, rows, topics):
    problems = {}
    for layer in LAYERS:
        try:
            rows[layer] = assess(exe, task, getattr(task, layer), monotonic_ns())
        except Exception:
            problems[layer] = traceback.format_exc()
    try:
        text, extra = context(exe, task, rows, topics)
    except Exception:
        problems["context"] = traceback.format_exc()
    if problems:
        rows["failures"] = problems
        raise ValueError("failed to evaluate " + ", ".join(problems))
    validate(task, rows)
    prompt = (task.prompt + f"\n全层次逻辑寄存器共不超过 {task.max_state} 位。"
              "不得加入存储器、锁存器或同步器。仅修改 BEGIN 和 END 之间的内容。"
              "\n按端口位宽的完整无符号范围工作，校验首拍同步复位后及后续每拍的沿前、沿后输出。")
    if task.wiring and not task.typed:
        prompt += "\n固定接线（实例端口 → 上级信号）：" + "，".join(
            f"{name} → {item[2]}" for name, item in task.wiring.items())
    if task.typed:
        prompt += "\n在 observe 区写两条直接字段赋值：分别读取 restored.tag 和 restored.value。"
    return dict(kind=task.kind, prompt=prompt, public=rows["start"]["public"]["error"],
                context=text, extra=extra, start=task.start, inputs=encode(task.vectors(0)))


def prepare(exe, out, tasks, schedule, revision, run):
    info = dict(revision=revision, prepare=run, passed=False, tasks={})
    try:
        info["environment"] = metadata(exe)
        skill, refs, topics = common(exe, info)
        prepared = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {}
            for name, task in tasks.items():
                row = info["tasks"][name] = {}
                futures[pool.submit(material, exe, task, row, topics)] = name
            for future in as_completed(futures):
                name = futures[future]
                try:
                    prepared[name] = future.result()
                except Exception:
                    info["tasks"][name]["failure"] = traceback.format_exc()
        if prepared.keys() != tasks.keys():
            raise ValueError("task preflight failed; read ai183-preflight")
        packets = []
        for slot in schedule.values():
            packet = dict(slot, **prepared[slot["task"]])
            if packet["arm"] == "lean":
                packet["context"] = ""
            packets.append(packet)
        public = dict(revision=revision, prepare=run, packets=packets, skill=skill, references=refs, explain=topics)
        encoded = host.encode(public) + "\n"
        host.packets(encoded)
        # The grader uses both arms' identical, immutable task identity.
        # Pass every sealed revision through the actual wire format before release.
        identity = dict(revision=revision, prepare=run)
        for slot in packets:
            for layer in LAYERS:
                answer = dict(id=slot["id"], number=1, files=getattr(tasks[slot["task"]], layer))
                payload = host.envelope(identity, [(answer, None)])
                if transport.decode(payload, revision) != dict(identity, submissions=[answer]):
                    raise ValueError("inconsistent submission transport")
        info["assignments"] = list(schedule.values())
        info["passed"] = True
        save_report(out / "packets.json", encoded)
    except Exception:
        info["failure"] = traceback.format_exc()
        raise
    finally:
        save_report(out / "preflight.json", host.encode(info) + "\n")


def grade(exe, out, tasks, schedule, revision, run):
    batch = transport.load()
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = []
        for item in batch["submissions"]:
            task = tasks[schedule[item["id"]]["task"]]
            pending.append((item, pool.submit(assess, exe, task, item["files"], monotonic_ns())))
        scores = [dict(future.result(), id=item["id"], number=item["number"]) for item, future in pending]
    result = dict(revision=revision, prepare=batch["prepare"], run=run, results=scores)
    save_report(out / "scores.json", host.encode(result) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "grade"))
    parser.add_argument("executable", type=Path)
    parser.add_argument("out", type=new_report)
    args = parser.parse_args()
    revision = os.environ["GITHUB_SHA"]
    run = int(os.environ["GITHUB_RUN_ID"])
    if (subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != revision
            or os.environ["GITHUB_EVENT_NAME"] != "workflow_dispatch"):
        raise ValueError("requires a dispatch on this checkout")
    suite = tasks()
    args.out.mkdir()
    command = prepare if args.action == "prepare" else grade
    command(args.executable.resolve(strict=True), args.out, suite, assignments(suite), revision, run)


if __name__ == "__main__":
    main()

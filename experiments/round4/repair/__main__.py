"""Issue the paired offline workspaces without hidden stimuli."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess

from . import HERE, ORDER, MODULES, PROMPTS, command, material, vectors


def paths(ir, pin):
    lines = []
    seen = set()

    def visit(unit, path, signal):
        key = path+"."+signal
        if key in seen:
            return
        seen.add(key)
        d = ir["definitions"][unit]
        if "." in signal:
            alias, port = signal.split(".", 1)
            child = d["instances"][alias]
            seen.remove(key)
            visit(child["definition"], path+"."+alias, port)
            return
        s = d["signals"][signal]
        idx = s.get("drive", s.get("bind", s.get("next")))
        if idx is None:
            return
        at = d["nodes"][idx]["at"]
        lines.append(f"{key}  {d['source']}:{at['line']}:{at['column']}")
        pending = [idx]
        while pending:
            node = d["nodes"][pending.pop()]
            if node["op"] == "ref":
                visit(unit, path, node["signal"])
            pending.extend(reversed(node["args"]))

    visit(ir["top"], ir["top"], pin)
    return lines


def prepare(name, work, compiler):
    task, trial = name.split("-")
    work.mkdir(parents=True, exist_ok=False)
    for path, source in material(task).items():
        (work/path).write_text(source)
    shutil.copyfile(HERE/"check.py", work/"check.py")
    shutil.copy2(compiler, work/"xumi")
    args = command(task)
    (work/"command.json").write_text(json.dumps(args)+"\n")
    public = "".join(json.dumps(row)+"\n" for row in vectors(task, False))
    (work/"public.jsonl").write_text(public)
    data = subprocess.check_output([compiler, *args, "--emit", "ir"], cwd=work)
    (work/"original.ir.json").write_bytes(data)
    initial = subprocess.run([compiler, *args, "--sim", "public.jsonl"], cwd=work,
                             capture_output=True, text=True)
    if initial.returncode != 1 or "E_MISMATCH" not in initial.stderr:
        raise ValueError(initial.stderr[:360])
    message = initial.stderr
    if trial == "trace":
        pin = re.search(r"signal=(\w+)", message)[1]
        message += "首差输出的静态驱动路径（不代表错误位置）\n"
        message += "\n".join(paths(json.loads(data), pin))+"\n"
    (work/"feedback.txt").write_text(message)
    prompt = PROMPTS[task]+"\n"+"""只改包内 .xum。保持各模块名称、端口、参数、时钟复位、子实例名称和层次，保留各模块职责。禁止硬编码样本、旁路或移除子模块。全部文件都可阅读。original.ir.json 是起始工程的真实编译结果。
从 start 起限时 300 秒。首稿前可运行至多三次 python3 check.py 公开检查，然后 python3 check.py first 保存首稿。首稿后至多一次同样的公开检查和一次修复机会。最后 python3 check.py final 保存终稿，可以与首稿相同。只允许在本目录阅读、编辑和调用上述命令，不执行其他编译、仿真或查阅外部内容。
初始公开首差如下。\n"""
    (work/"task.txt").write_text(prompt)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["pack"])
    cli.add_argument("directory", type=Path)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    print("compiler", sha256(compiler.read_bytes()).hexdigest())
    for name in ORDER:
        prepare(name, args.directory/name, compiler)
        print(name)


if __name__ == "__main__":
    main()

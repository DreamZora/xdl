"""Issue new independent repair tasks in fresh directories."""
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
TOP = dict(A="Thermal", B="Dispatch", C="Midpoint", D="Beacon")


def command(compiler, case, mode=None):
    args = [compiler, TOP[case]+".xum"]
    if case == "A":
        args.extend(["--lib", "Probe.xum"])
    if case == "D":
        args.extend(["--timing", mode+".xumt"])
    elif mode:
        args.extend(["-P", f"W={mode}"])
    return args


def packet(case, root):
    """The instructions and relative paths are identical in every location."""
    dest = root/case
    dest.mkdir(parents=True)
    for file in (HERE/case).iterdir():
        text = file.read_text()
        if file.name == "TASK.md":
            text += """
## 作答办法

只允许读写本题目录。直接保存到原文件，不添加文件，不修改 TASK.md，不访问仓库或其他资料，不编译、不测试、不提交。以 date +%s%N 记录首次读题前和完成后的时间。首稿 300 秒内交付，回复两次时间及改动文件名。如收到公开诊断，保留首稿后由原会话在同一目录另用 120 秒修复一次。组织方会先核对允许范围和默认参数下编译，另用独立激励、故障和综合网表检验功能。未通知修复时不要继续编辑。
"""
        (dest/file.name).write_text(text)


def public(compiler, case, folder):
    expected = {p.name for p in (HERE/case).iterdir()}
    if (expected != {p.name for p in folder.iterdir()}
            or any(p.is_symlink() or not p.is_file() for p in folder.iterdir())):
        return "unexpected files"
    for mode in (("day", "night") if case == "D" else (None,)):
        result = subprocess.run([*command(compiler, case, mode), "--emit", "timing"],
                                capture_output=True, text=True, timeout=30, cwd=folder)
        if result.returncode:
            return result.stderr.strip()
    return None

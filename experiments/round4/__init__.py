"""Generate independent paired edit prompts and a private-at-submission scorer."""
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import subprocess

from ..round1.generate.__main__ import chain
from ..round2.elastic.cases import ELASTIC

HERE = Path(__file__).resolve().parent
TASKS = ("width-old", "queue-lib", "queue-old", "width-local")
PROMPTS = {
    "width": """更新 Step.xum，在不改端口和复位的条件下把 advance 为真时的增量从固定 1 改成 fast 为真时 131、否则 7。以 W 位回绕。load 与 advance 同时为真时装载 data_in 优先。q 仍为当前寄存器。所有参数配置都要工作。保持增量仅在一个局部 let 中定义，使用原有风格。""",
    "queue": """更新 Chain.xum，把 3 级链扩至 4 级，顶层端口、参数范围及同步高复位保持原样。不增加旁路。每级容纳 1 项，总容量 4；连续就绪时在 t 沿接受的项最早在 t+3 沿后可见、t+4 沿交付。下游停顿时保持，满时允许同拍出入。无效期 data_out 必须为零。保留现有的逐级实现方法，若用库则库为只读。""",
}
STEP = """module Step[W: pos = 8](
    in clk: clock, in rst: bit, in load: bit, in data_in: uint[W],
    in advance: bit, in fast: bit, out q: uint[W]
) where W >= 8 {
    sync rising(clk) reset high(rst) {
        reg count: uint[W] = 0
        let delta = (count & 0) +% 1
        next count = load ? data_in : advance ? count +% delta : count
        drive q = count
    }
}
"""


def material(task):
    if task not in TASKS:
        raise ValueError(task)
    source = "Step.xum" if task.startswith("width") else "Chain.xum"
    if task == "queue-lib":
        stored = ELASTIC.read_text().replace("module Elastic", "module Stored").replace(
            "full ? payload : 0", "payload")
        text = chain(3).text().replace(" = Elastic[", " = Stored[").replace(
            "drive data_out = s2.data_out", "drive data_out = s2.valid_out ? s2.data_out : 0")
        return {source: text, "Stored.xum": stored}
    if source == "Step.xum":
        text = STEP if task == "width-old" else STEP.replace(
            "let delta = (count & 0) +% 1", "let delta: uint[W] = 1")
        return {source: text}
    return {source: (HERE.parent/"round2/elastic/Chain.xum").read_text()}


def prepare(task, work):
    work.mkdir(parents=True, exist_ok=False)
    for file, text in material(task).items():
        (work/file).write_text(text)
    rules = PROMPTS[task.split("-")[0]]
    if task.startswith("width"):
        rules += (" 允许使用局部类型标注 let delta: uint[W] = expr，禁止定宽后缀。"
                  if task.endswith("local") else " 仅允许未标注的 let，禁止定宽后缀。")
    (work/"task.txt").write_text(rules+"\n")


def vectors(task, width):
    mask = (1 << width)-1
    rng = Random(4005 + width)
    width_task = task.startswith("width")
    count, fifo, held = 0, [], None
    for n in range(512):
        reset = int(n in (0, 65, 141, 354))
        word = rng.randint(0, mask)
        if width_task:
            load, advance, fast = (n >> 2 & 1, n & 1, n >> 1 & 1)
            if n % 16 == 7:
                word = mask-2
            ins = dict(rst=reset, load=load, advance=advance, fast=fast, data_in=word)
            before = dict(q=count)
            count = 0 if reset else word if load else (count+advance*(131 if fast else 7)) & mask
            after = dict(q=count)
        else:
            ready = int(n >= 492 or n % 25 >= 9 and rng.randrange(4) != 0)
            if n < 492 and held is None and rng.randrange(6):
                held = word
            ins = dict(rst=reset, ready_out=ready, valid_in=int(held is not None),
                       data_in=word if held is None else held)

            def observe(edge):
                valid = int(bool(fifo) and fifo[0][0] <= edge)
                return dict(valid_out=valid, ready_in=int(len(fifo) < 4 or ready),
                            data_out=fifo[0][1] if valid else 0)

            before = observe(n)
            if reset:
                fifo.clear()
                held = None
            else:
                if ready and before["valid_out"]:
                    fifo.pop(0)
                if held is not None and before["ready_in"]:
                    fifo.append((n+4, held))
                    held = None
            after = observe(n+1)
        row = dict(inputs=ins, expect=after)
        if n:
            row["before"] = before
        yield row


def grade(task, text, work, compiler):
    """No shell, no user-supplied options, fixed libraries, parameters and stimuli."""
    prepare(task, work)
    name = next(iter(material(task)))
    (work/name).write_text(text)
    cmd = [compiler.resolve(), name]
    if task == "queue-lib":
        cmd += ["--lib", "Stored.xum"]
    results = {}
    for width in ((8, 9, 16, 37) if name == "Step.xum" else (1, 7, 8, 16)):
        content = "".join(json.dumps(r)+"\n" for r in vectors(task, width))
        (work/"inputs.jsonl").write_text(content)
        p = subprocess.run([*cmd, "-P", f"W={width}", "--sim", "inputs.jsonl"],
                           capture_output=True, cwd=work, timeout=12)
        ok = not p.returncode and json.loads(p.stdout.splitlines()[-1]) == dict(
            status="ok", engine="interpreter", samples=512, checked=512)
        results[str(width)] = dict(passed=ok, diagnostic=p.stderr.decode().strip()[:550],
                                   vectors=sha256(content.encode()).hexdigest())
    return results

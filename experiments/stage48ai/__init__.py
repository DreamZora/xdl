"""Paired, anonymous bit-operation edits. No oracle or test access in the public packets."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASKS = ("a-short", "b-explicit", "b-short", "a-explicit")
WIDTHS = tuple(range(9, 17))
FILES = {"a": "Align.xdl", "b": "Record.xdl"}

GUIDE = """语法提示
输入与寄存器为逻辑 bit 或无符号位向量 uint[W]。bit 与 uint[1] 不同。slice(x,hi,lo) 为包含两端的 uint 组合切片，bit_at(x,i) 读出一个 bit，最低位编号 0。索引必须是展开期自然数，可写 W - 1。cat(a,b) 把 a 放高位、b 放低位，接受 bit 或 uint，返回拼接后的 uint。&、|、^ 两侧类型一致。条件运算 cond ? a : b 的 cond 必须是 bit，两个分支要同型，整数常量可从另一支获得类型。所有 next 同时读取旧状态，局部 let 必须先声明后使用。
"""
BRIEFS = {
    "a": """修改 Align.xdl 的组合部分。现有实现只按 distance 低 3 位左移。现在 take 为 1 时，right=0 逻辑左移、right=1 逻辑右移，移量使用 distance 的完整无符号值 0 到 31。保留 W 位，移出位丢弃，补入位全为 0，移量大于等于 W 时结果全零。take 为 0 时保持原值。上升沿接受并在该沿后可见。
""",
    "b": """修改 Record.xdl 的组合部分。现有实现只将采样值算术右移 1 位。每笔交易在上升沿 n 接受 valid=1 的输入，n+1 沿后 done=1 并输出同一笔 packet。新要求为 half=1 仍算术右移 1 位，half=0 改为按完整 distance 无符号值 0 到 31 算术右移。始终按原 reading 的最高位补入，移量大于等于 W 时全部填该位。移完之后若 invert=1 就翻转结果的每一位。packet 低 W 位为处理后的采样值，高 9 位仍是 3 份相同 label 顺次拼接，不参与翻转。无效响应全零。控制、标签和数据不能错拍。
""",
}
METHOD = {
    "explicit": """保持现有显式写法。用 bit_at、slice、cat、逐级选择和普通位运算实现移位与重复，不能使用移位或重复内建、字面量后缀、生成器或外部库。
""",
    "short": """采用本题提供的组合操作。shl(x,k)、shr(x,k)、sar(x,k) 对 uint 依次作逻辑左移、逻辑右移、按最高位填充的算术右移，保留原宽，k 是自然数常量或 uint，支持全范围包括超宽。repeat(x,N) 将一个 bit 或 uint 重复拼接 N 份，结果为 uint，N 是展开期正常量。全部移位都用相应操作，若题目涉及重复拼接标签和逐位展开控制，都用 repeat。不要用字面量后缀、生成器或外部库。
""",
}
RULES = """要求覆盖所有 W=9..16。只改空行之间的 let 区域，可以增删和改名，保留被 next 引用的名称。其余代码包括端口、参数、同步复位、状态、next 和 drive 原样保留。
"""


def material(task):
    if task not in TASKS:
        raise ValueError(task)
    kind, style = task.split("-")
    name = FILES[kind]
    text = (HERE / Path(name).with_suffix(".xum")).read_text()
    if style == "short":
        old = text.split("\n\n")[1]
        replacement = ("        let shifted = shl(data_in, slice(distance, 2, 0))"
                       if kind == "a" else
                       "        let half_data = sar(reading_q, 1)\n"
                       "        let prefix = repeat(label_q, 3)\n"
                       "        let payload = half_data")
        text = text.replace(old, replacement, 1)
    return {name: text, "TASK.txt": BRIEFS[kind]+RULES+GUIDE+METHOD[style]}


def prepare(task, path):
    path.mkdir(parents=True)
    for name, text in material(task).items():
        (path/name).write_text(text)

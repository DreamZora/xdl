"""Isolated, paired edits for full-width multiplication."""
from pathlib import Path

from experiments.legacy_release import ROOT as V1

HERE = Path(__file__).resolve().parent
LIB = V1/"stdlib"/"std"/"product.xdl"
TASKS = ("a-library", "b-native", "b-library", "a-native")
WIDTHS = ((1, 1), (1, 8), (8, 1), (4, 5), (5, 4), (8, 8))
FILES = {"a": "Address.xdl", "b": "Difference.xdl"}

BRIEFS = {
    "a": """修改 Address.xdl 的组合部分。现在只计算无符号的 row × row_step。新要求是每个 take=1 的上升沿更新 offset，结果在该沿后可见。swap=0 时计算 row × row_step + col × col_step，swap=1 时计算 col × row_step + row × col_step。所有输入均按无符号数处理，保留全部有效位和最后的进位。take=0 保持旧值，复位优先。
""",
    "b": """修改 Difference.xdl 的组合部分。现在只计算 reading × gain。新要求是每笔在上升沿 n 接收的 valid=1 样本，在 n+1 沿后令 done=1 并回传该笔 tag 和结果 data_out。reverse=0 计算 (reading − baseline) × gain，reverse=1 计算 (baseline − reading) × gain。reading、baseline、gain 都是补码，差值在乘前不得截位，乘积按完整补码位型输出。方向、增益、读数、基线和标签必须来自同一笔输入。空拍响应为零，复位清空在途数据。
""",
}
GUIDE = """仅改两个空行之间的组合区域，可以增删和改名，保留 next 引用的 result。其余代码原样保留，不加状态、模块或生成器。覆盖 W 和 S 各自为 1..8 的全部组合。
XDL 语法提示
逻辑类型 bit 与向量 uint[1] 不同。let 先定义后使用。硬件加法 +& 保留进位，两个同宽 uint 相加输出宽一位。+% 和 -% 是同宽加减，保留原宽低位。bit_at(x,i) 得到一个 bit，最低位为 0，索引只能是静态自然数表达式，如 W - 1。cat(a,b) 把 a 放高位、b 放低位，接受 bit 或 uint，得到拼接后的 uint。条件选择 c ? a : b 中 c 为 bit，两个分支应同型。next 同时读取旧状态。* 仅供展开期常量使用。
"""
METHOD = {
    "library": """全部乘法都用已导入的 P.XUnsignedProduct 或 P.XSignedProduct。按模板用 inst 声明并提供正宽参数 A、B，输入 a 为 uint[A]，b 为 uint[B]，可连接表达式。丢弃模板旧实例也可。输出 .product 为 uint[A+B]，前者按无符号相乘，后者将两个操作数均按补码相乘。禁止其他库、内建乘法或手写部分积。
""",
    "native": """全部乘法都用 umul(a,b) 或 smul(a,b)。a 和 b 分别为已定宽的 uint[A] 和 uint[B]，可直接传表达式。结果为 uint[A+B]，前者按无符号相乘，后者将两个操作数均按补码相乘。禁止库、实例或手写部分积。
""",
}


def material(task):
    if task not in TASKS:
        raise ValueError(task)
    kind, style = task.split("-")
    name = FILES[kind]
    text = (HERE / Path(name).with_suffix(".xum")).read_text()
    if style == "native":
        text = text.removeprefix("import std.product as P\n")
        start = text.index("        inst ")
        end = text.index("\n\n", start)
        expr = "umul(row, row_step) +& 0" if kind == "a" else "smul(sample, gain_q)"
        text = text[:start]+"        let result = "+expr+text[end:]
    return {name: text, "TASK.txt": BRIEFS[kind]+GUIDE+METHOD[style]}


def prepare(task, path):
    path.mkdir(parents=True)
    for name, text in material(task).items():
        (path/name).write_text(text)

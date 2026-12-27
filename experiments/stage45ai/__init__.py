"""Frozen public packets. Deliver just the generated directory to one participant."""

from hashlib import sha256
from pathlib import Path

from ..stage45a import sources

HERE = Path(__file__).resolve().parent
TASKS = ("a-plain", "b-typed", "b-plain", "a-typed")
PARAMS = (4, 6, 7, 14, 15, 254, 255, 256)
BRIEFS = {
    "a": """修改 Qualifier.xdl 和 DualFilter.xdl。每路以自己的参数 H（即该路的 HOLD）连续计有效样本。将慢档切换到高电平和低电平所需的样本数分别改成 H+1 和 H。快档分别改成 H-2 和 3。对所有 H >= 4 生效。暂停保留计数，切档沿用累积样本并在当前有效样本达到或超过新阈值时立即切换。遇到稳定电平的有效样本清掉累积，changed 只在实际切换沿后为 1，复位仍优先。
计数器、阈值和各自 pending 输出都使用刚好足以表示 H+1 的位宽。右路参数仍比左路大 1。阈值只在原来的 let limit 定义一次。除上述位宽外不改接口，保留模块、参数、两路连接、状态数量与一拍语义。""",
    "b": """修改 Charge.xdl。更新计费规则，同时修复连续输入时可能取错费率的错拍。对所有 BASE >= 4，急件且特殊时费用为 BASE+1，急件不特殊为 BASE，普通件且特殊为 BASE-1，普通件不特殊为 1。费用用刚好能表示 BASE+1 的位宽，只在原来的 let fee 定义一次。金额与费用做保留进位的加法。
在上升沿 n 接受 valid=1 的交易，在 n+1 沿后输出对应的 done、billed、tag 和 priority_seen。所有字段必须来自同一笔输入，不受下一拍输入影响。flush 在该沿丢弃在途和新输入，清空响应。复位仍优先，无效响应全零。不得改变接口、参数、状态或延迟。""",
}
GUIDE = """本题的 XDL 语法提示
bits(x) 表示非负常量 x 所需的最小位数。在类型和展开期 const 名 = 表达式 中可用参数与自然数进行 +、-、*。const 放在 sync 之前。硬件数值运算 +% 保持原宽，+& 多一位。0 和 1 等无类型常量可从赋值目标或同类操作数获得宽度。任一嵌套选择都需要结果类型来源。所有 next 在有效沿同时采样旧值。不要写类型后缀。
"""


def material(task):
    kind, style = task.split("-")
    if kind == "a":
        files = {"DualFilter.xdl": (HERE.parent/"stage45a/DualFilter.xdl").read_text(),
                 "Qualifier.xdl": sources()[style == "typed"]}
    else:
        text = (HERE/"Charge.xdl").read_text()
        if style == "typed":
            text = text.replace("let zero = amount_q & 0\n        let fee =",
                                "let fee: uint[bits(BASE + 1)] =").replace("zero | ", "")
        files = {"Charge.xdl": text}
    method = ("沿用局部显式 uint 类型标注，常量选择不要借用数据线定宽。" if style == "typed"
              else "沿用无标注局部 let，保留已有从硬件线构造同宽零的方式。")
    return files | {"TASK.txt": BRIEFS[kind]+"\n"+method+"\n"+GUIDE}


def prepare(task, path):
    if task not in TASKS:
        raise ValueError(task)
    path.mkdir(parents=True)
    for name, text in material(task).items():
        (path/name).write_text(text)


def digest(text):
    return sha256(text.encode()).hexdigest()

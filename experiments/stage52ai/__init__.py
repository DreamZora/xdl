"""Two anonymous paired edits with the same pin contracts."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASKS = ("a-native", "b-plain", "b-native", "a-plain")
WIDTHS = (1, 2, 5, 8, 17, 31)
FILES = dict(a="Decode.xum", b="Detect.xum")

BRIEF = dict(
    a="""修改 Decode.xum 的组合部分。原来接收一个四字数据块后原样输出。现在对块内 4 个 W 位字做分段前缀异或。最低 W 位为第 0 字，按 0、1、2、3 依次处理。第 i 字若 heads 第 i 位为 1，直接输出该字。否则输出该字与上一字已解码结果按位异或的值，其中第 0 字的前驱为本块 seed。结果各字放回原位置。每个块独立，握手和停顿逻辑保持原样。""",
    b="""修改 Detect.xum 的组合部分。原来每个有效符号直接标记并回报原值。现在识别连续三个有效符号为 101 的结尾，允许重叠，例如 10101 的两个结尾都命中。valid=0 时不读符号，保持识别状态，报告清零。有效符号在上升沿接受，沿后 report 最高位是本次是否命中，低 W 位是本次 value，命中时再加 1 并按 W 位回绕。保留三种状态，依次表示无匹配前缀、末尾为 1 和末尾为 10。""",
)

METHOD = {
    "a-plain": "输入量为 src_data、src_heads、src_seed，用普通 let 显式写出四字逻辑。",
    "a-native": """用方向接口 src.data、src.heads、src.seed 读输入，保留 for i in 4 展开 0..3。循环内用 if i == 0 { ... } else { ... } 静态选择第 0 字的前驱。可写 let x[i] = ...，后续用 x[i - 1] 读前项，未选分支不展开。""",
    "b-plain": "使用原有两位状态编码 0、1、2，用 let 和 cat 拼接报告。可写 let advance: uint[2] = ...。",
    "b-native": """用 Phase.Idle、Phase.One、Phase.Prefix 三个枚举值及 == 和条件选择。保留 Mark 构造和 pack，首个字段占最高位。增分选择只能在 score 的 return 表达式内实现，函数返回 uint[W]，参数 x 和 ok 分别是原值和是否命中。可改 score 函数体内的表达式。""",
}

GUIDE = """\n覆盖 W=1..31。只改两空行间的组合区域，除明确允许的函数体外，其余原样保留。禁止使用额外模块、寄存器、外部库和生成器。let 先定义后使用。bit 与 uint[1] 不同。slice(x,hi,lo) 取含两端的 uint，bit_at(x,i) 取逻辑 bit，索引为静态自然数。cat(高位,低位) 得到拼接后的 uint。^ 为同宽按位异或，& 为按位与，+% 为同宽回绕加法。条件选择 c ? a : b 中 c 必须为 bit，两分支同型。next 读取沿前状态。\n"""


def material(task):
    if task not in TASKS:
        raise ValueError(task)
    name = FILES[task[0]]
    source = name.replace(".xum", "Native.xum") if task.endswith("native") else name
    return {name: (HERE/source).read_text(), "TASK.txt": BRIEF[task[0]]+"\n"+METHOD[task]+GUIDE}


def prepare(task, path):
    path.mkdir(parents=True)
    for name, text in material(task).items():
        (path/name).write_text(text)

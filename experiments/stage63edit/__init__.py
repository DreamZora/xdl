"""Two independent edits of the same hardware and two timing scenarios."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
REFERENCE = HERE.parents[1]/"examples/stage61"
ORDER = ("a-scenario", "b-timing", "b-scenario", "a-timing")
SCENARIOS = ("related.toml", "reviewed.toml")
TOP, LEAF, TIMING = "EventMeter.xum", "Toggle.xum", "budgets.xumt"
SOURCE = TOP, LEAF, TIMING, *SCENARIOS
TASKS = {
    "a": """调整两个场景的完整同步复位输入预算。发送端最小 125 ps、最大 375 ps，接收端最小 150 ps、最大 450 ps。
保持端口和所有硬件源码不变。""",
    "b": """接收侧板级接线变更。仅将顶层 rx_rst 改名为 sink_clear，在两个场景中将它的最小延迟改为 175 ps、最大延迟改为 525 ps。
仅替换 EventMeter.xum 的这一输入声明、域的复位引用和传给子模块的实参。子模块的形参名 rx_rst 不变。发送侧预算不变。""",
}
METHOD = {
    "scenario": "只在 related.toml 和 reviewed.toml 各自的 [resets.端口] 中维护复位预算。数值为以 ns 计的字符串。不能改 budgets.xumt。",
    "timing": "只在两个场景共用的 budgets.xumt 的 reset 语句中维护复位预算。数值可用 ns 或 ps。不能改 related.toml 或 reviewed.toml。",
}


def packet(key):
    if key not in ORDER:
        raise ValueError(key)
    task, method = key.split("-")
    files = {name: (REFERENCE/name).read_text() for name in SOURCE}
    if method == "timing":
        for name in SCENARIOS:
            files[name] = files[name].split("\n[resets.")[0]
        files[TIMING] = files[TIMING].replace("}\n", """    reset tx_rst relative rising(tx_clk) min 0.1ns max 0.2ns
    reset rx_rst relative rising(rx_clk) min 0.1ns max 0.2ns
}
""")
    files["TASK.txt"] = f"""修改双钟工程 EventMeter。发送侧为 tx，接收侧为 rx。
{TASKS[task]}

{METHOD[method]}
每个场景、每根复位线必须恰好有一个预算，分别参考本域的主时钟上升沿。
保持两个时钟周期、时钟关系、豁免、其他 I/O 预算、复位极性和电路行为不变。
只做要求的替换，不重排、不改其他行或文件。Toggle.xum 只读。
"""
    return files


def write_packet(key, dest):
    dest.mkdir(parents=True)
    for name, value in packet(key).items():
        (dest/name).write_text(value)

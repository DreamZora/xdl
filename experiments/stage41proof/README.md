# 41b　队列有效前缀的独立复核

## 事前约定

按 [41b 计划](../stage41b/README.md)验收[候选分派器](../stage41b/Dispatch.xum)。先对照 [40b](../stage40b/README.md) 原始输入和逐笔判据。两拍、三拍分别查全部可见引脚、解释器及四格式综合前后。保留原有三个故障和首差，比较吞吐、状态、清空和停顿。同一配置的证明与回放必须使用相同的直接网表。

再独立检验实际字级与直接门级 RTLIL 的队列状态转移。每拍中，可见的返回项视作存储队列末尾附加的一项。若本拍交付，删掉该队首，剩余项全部保存。不使用候选的逐槽使能算法推导写入位置。取消或复位时屏蔽所有输出并清空控制状态。

- 以任意合法的当前状态为起点，队列长度 0～4，有效位按低位起的连续前缀表示。总占用等于已存项加上 L+1 级返回流水中的有效位数，至多四项。每个已存字为 83 个任意位，未用槽和无效标签不限。覆盖当前输出、接受和交付、下一拍所有有效槽的每一位、有效前缀、占用和元数据。未用槽载荷不要求保持。
- 任意旧状态下分别单独验证复位与取消。检查约束可满足，留空队列直通、关读保持、满边界和同拍交换证据。另注错前缀或中间有效槽使其必须得到反例。仅做二态核验，不外推四态、时序或功耗。

## 从仓库根复测

离线检查需要 Python 3.11+，全量回放另需编译器、Yosys 0.52、Icarus 12.0 和 vvp。每轮使用新的 `target/stage41proof/run-*` 目录。编译器摘要变化单列，输出、依赖、外部工具和观察结果须与原归档相同。

```sh
set -eu
python3 -m unittest discover -s experiments/stage41proof -t .
cargo build --locked --release --bin xumi
log=$(mktemp)
python3 -m experiments.stage41proof.hardware --compiler target/release/xumi --jobs 2 --compare > "$log"
cat "$log"
python3 -m experiments.stage41proof "$(head -1 "$log")" --compiler target/release/xumi --compare
```

[硬件检查](hardware.py)第一行报告本轮目录。第二个程序读取同一目录的实际产物，复查工具与网表身份后，在子目录保存独立的 Yosys 脚本、转换前连线和完整 SAT 日志。见[报告](../../docs/stage-41proof.md)。离线核对摘要不计作重新运行 SAT。

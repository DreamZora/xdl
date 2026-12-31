# 第 92 阶段 · 逐位替换和变化判定

**建议优先考虑分组选择树，保留显式写法。** 32 位组件的通用组合单元从 255 降到 127，原先增加的 GPIO 单元也全部消除。代价是展开后信号和输出文本增多，部分工程映射为更多 LUT，解释回放变慢。[独立工程](stage-92-maskhold.md)、[修改](stage-92-maskedit.md)和[组合验收](stage-92-hold.md)后，正式库选用分组选择树，超过 64 位使用向量实现。本页保留两版及三个实际调用点的原始对照。

## 组合合同

逐位选择已经在端口上的两个等宽字。掩码位为 1 选新值，为 0 选原值，未知时两个相同的已知输入仍给出确定位。只要某位确定改变，`changed` 为 1。所有位均确定不变才为 0，其余为未知。无时钟、寄存器、写入或额外周期。由工程决定是否接受、写到哪里、何时提交。已有[掩码 RAM 写端口](../examples/dma/SharedRam.xum)继续原生写入，不引入额外读取、仲裁或读改写。

```xumi
import std.bits as B

module Unit[W: pos = 8](
    in prior: uint[W], in replacement: uint[W], in mask: uint[W],
    out merged: uint[W], out changed: bit
) {
    inst unit = B.XMaskMerge[W = W](prior = prior, replacement = replacement, mask = mask)
    drive merged = unit.merged
    drive changed = unit.changed
}
```

- [冻结版](../experiments/stage92/candidate/std/XMaskMerge.xdl)来自 `9f303f4d`，保持[早期实验](../experiments/stage78mask/README.md)的等值保护。直接把异或增量叠加到旧值上，可能把已确定的替换结果变成未知。两版都另用 `((prior ^ replacement) & mask) != 0` 算变化，避免将未选中的未知位误作可能改变。
- [树版](../experiments/stage92/mask/optimization/std/XMaskMerge.xdl)独立冻结于 `4cb40083`。用普通 Xumi 静态生成每个有效八位组的逐位选择，再平衡拼接，最多六层 `cat`。W 大于 64 时原向量公式避免逐位生成。64 是实现切换点。两版都接受正位宽，8、32 为声明覆盖，其他本轮样本收到一条 `N_UNVERIFIED_PARAMS` 提示后继续执行。
- 负例分别拒绝 W 为 0、单比特误接八位掩码、缺少库根。在 [Unit](../experiments/stage92/mask/Unit.xum) 上得到 `E_PARAM` 第 3 行第 13 列、`E_TYPE` 第 7 行第 86 列、`E_IMPORT` 第 1 行第 8 列。逐宽验证实际绑定、文件摘要、端口引用、来源位置和双 RTL 引脚名。

## 未知位和硬件

[参考模型](../experiments/stage92/mask/__init__.py)独立枚举每一位旧值、新值和掩码的所有二态补全，取一致结果。另用整字补全核对全部 729 个两位组合。举例，三个输入依次为 `x,1,1` 时输出 `1,x`，为 `1,1,x` 时输出 `1,0`，为 `0x,11,11` 时输出 `11,1`。未选中的未知旧位原样传递时 `changed` 仍可为 0。

W 依次取 1、2、3、7、8、9、13、31、32、33、63、64、65、129。前三组穷举 0、1、X，其余按位走查、重复三值和固定种子混合。**每版 28,184 组输入，24,242 组带未知位**。[解释器](../experiments/stage92/mask/Unknown.xum)保持时钟低电平，利用首沿前未初始化寄存器注入 X，逐位比对值和已知掩码。硬件直接驱动 [Unit](../experiments/stage92/mask/Unit.xum)，查 Verilog、SystemVerilog、字级 RTLIL、门级 RTLIL 的综合前与 `synth -flatten -noabc` 后结果。两级 RTLIL 先由 Yosys 转为 Verilog 供 Icarus 回放。九条路径的两路输出都与独立预期相符。

下表列出两个输出均被使用时的通用组合单元、拓扑深度和四路的 LUT4 数量范围。所有配置均为零触发器。[逐格式归档](../experiments/stage92/mask/results.json)保留全部宽度、输入和预期摘要、X 差异及导出字节数。

| W | 通用单元，冻结 → 树 | 通用深度 | LUT4，冻结 → 树 | LUT 深度 |
| --- | --- | --- | --- | --- |
| 1 | 7 → 3 | 4 → 2 | 2 → 2 | 1 |
| 8 | 63 → 31 | 5 | 18 → 18 | 3 |
| 31 | 247 → 123 | 7 | 69～72 → 72 | 4 |
| 32 | 255 → 127 | 7 | 74～75 → 74～75 | 4 |
| 63 | 503 → 251 | 8 | 147 → 147 | 4 |
| 64 | 511 → 255 | 8 | 149 → 149 | 4 |
| 65 | 519 → 519 | 9 | 149 → 149～150 | 5 |
| 129 | 1,031 → 1,031 | 10 | 294～300 → 294～300 | 5 |

**LUT 二态证明和未知位回放分开判断。** 额外执行 `abc -lut 4`，用独立 Verilog 逐位选择及最终值与旧值比较，Yosys SAT 对 112 份映射逐一证明所有二态输入下两路输出一致。Yosys 输出的 LUT 查表模型在含 X 的地址上会丢失部分确定位。每版每种格式的 28,184 组中，`merged` 有 14,388 组、`changed` 有 9,210 组出现额外 X，两类可重叠。未发现错误确定值。**LUT 回放未通过严格未知位一致性**。这些计数和逻辑层数不能推导器件面积或物理频率。

## 工程替换

[复测程序](../experiments/stage92/mask/clients.py)从原文件生成对照，逐项核对调用者摘要。下表每格为通用组合单元数、通用深度、LUT4 数、LUT 深度。GPIO 保留 32 个触发器，其余为组合逻辑。每版合计 67,199 个观察点，逐端口核对解释器、显式 ORC 及四格式的综合前、通用综合后、LUT 映射后二态行为。

| 调用者 | 显式写法 | 冻结版 | 树版 |
| --- | --- | --- | --- |
| GPIO 四路 | 122 / 12 / 53 / 4 | 250 / 12 / 82 / 4 | 122 / 12 / 53 / 4 |
| ProductView V | 260 / 22 / 93 / 8 | 278 / 22 / 90 / 8 | 253 / 22 / 96 / 8 |
| ProductView SV | 260 / 22 / 95 / 8 | 276 / 22 / 90 / 8 | 248 / 22 / 99 / 8 |
| ProductView RTLIL | 264 / 22 / 100 / 8 | 278 / 22 / 90 / 8 | 246 / 22 / 93 / 8 |
| ProductView 门级 | 197 / 18 / 94 / 8 | 213 / 18 / 88 / 8 | 181 / 18 / 89 / 8 |
| MaskedPick V、SV | 90 / 15 / 32 / 4 | 122 / 18 / 32 / 4 | 90 / 15 / 32 / 4 |
| MaskedPick RTLIL | 90 / 15 / 31 / 4 | 122 / 18 / 32 / 4 | 90 / 15 / 32 / 4 |
| MaskedPick 门级 | 78 / 12 / 32 / 4 | 110 / 15 / 32 / 4 | 78 / 12 / 32 / 4 |

1. [ApbGpio](../examples/mcu/ApbGpio.xum)由四个字节选择改为选通位各复制八次后合并。保持地址、复位、接受条件和寄存器。320 行输入覆盖所有字节选通、重复写、错误和禁止访问。首行只查沿后，其余均查沿前沿后。把字节 1 错接到选通位 0，第 6 拍沿后应为 84，实为 340。若只是固定字节选择，保留四个选择表达式更短。
2. [ProductView](../examples/word_view/ProductView.xum)保留乘积、符号处理、动态位移、旧字段与越界保护，在 [XWindow](../experiments/stdlib/std/XWindow.xum) 内只换字段合并。穷举全部 65,536 个输入。漏掉越界保护，第 50 组应为 0，实为 64。移位先绑定再传入，直接嵌入实参曾触发的 SV 宽度告警已有[单独复现和修复](stage-92-port-widths.md)。此处 SV 映射的树版比原写法增加 4 个 LUT4。
3. [MaskedPick](../examples/std/MaskedPick.xum)保留后续最低置位选择和多位检测，显式基线用八个逐位选择拼接。两边共用相同 XFirstOne 源码。1,024 组覆盖相等、全不选和单点变化。错把非空掩码当作变化，第 1 组就会误报。以上三个故障均由解释器捕获并保留首差。
4. 已揭盲的 [CalReceipt](../experiments/stage92/hold/) 在临时副本中仅换树版，重跑原轨迹、故障和四格式。只引入掩码组件时，含 45 个触发器的通用单元总数从 200 / 197 降至 148 / 145，深度仍为 13 / 14，后一数为门级路径。此项只记回归。

## 展开和等待

W 为 32 时模块映射信号从 7 到 68，归一化两份路径后的 SV 从 1,153 到 6,371 字节。W 为 64 时为 7 到 116 个信号、1,153 到 10,915 字节。W 为 65 时切回向量公式，信号数为 8。

[首次计时](../experiments/stage92/mask/latency.json)和约三分钟后的[复测](../experiments/stage92/mask/repeat.json)使用摘要相同的带 LLVM 的 release 程序，绑在逻辑核 27，未独占。两次起止的一分钟负载分别为 11.25 到 10.75 和 6.41 到 6.62。各操作先预热，再做 32 对交替先后顺序的全新进程，包含进程启动、库解析、编译、执行和输出传输。模拟使用解释器，2,048 个二态样本逐个检查，输出摘要一致。表中为毫秒中位数，末列为两个窗口各 32 对的配对耗时比中位数。W 为 64 时，检查同一批输入分别多等 1.634 和 2.259 毫秒，两轮的相对增量都约 15%。两轮绝对时间有较大差异，不能据此给出固定延迟保证。

| W | 首次导出 SV，冻结 → 树 | 首次检查 2,048 组 | 复测检查 2,048 组 | 解释运行比值 |
| --- | --- | --- | --- | --- |
| 8 | 9.077 → 9.132 | 10.112 → 10.439 | 9.953 → 10.239 | 1.029 / 1.026 |
| 32 | 8.750 → 9.075 | 10.238 → 11.145 | 10.364 → 11.117 | 1.088 / 1.085 |
| 64 | 9.189 → 9.799 | 10.786 → 12.420 | 15.664 → 17.923 | 1.153 / 1.149 |
| 65 | 9.302 → 9.378 | 12.171 → 12.253 | 13.052 → 12.799 | 1.013 / 1.010 |

## 从仓库根复测

下列命令按[第 92 阶段的独立检出步骤](stage-92.md#复测)在 `b661e4ba` 中运行，使用当时的 XDL 程序和 `.xdl` 库索引。

需要完整 Git 历史、Python 3.11+、Icarus 12、Yosys 0.52 含 ABC、LLVM 21 及带 ORC 的 release 程序。若普通版与 ORC 程序分开构建，主命令另加 `--orc` 指定后者。用 `--optimized-root` 复核相同树版从其他显式根导入。初始归档使用 `target/release/xdl`，修复 SV 宽度后使用普通版和 ORC 版又跑了一次，观察值和代价均一致。

```sh
python3 -m unittest discover -s experiments/stage92/mask -t .
cargo build --locked --release --features llvm-orc --bin xdl --target-dir target/mask-orc
python3 -m experiments.stage92.mask --compiler target/mask-orc/release/xdl --jobs 4
python3 -m experiments.stage92.mask.latency
taskset -c 27 python3 -m experiments.stage92.mask.latency --compiler target/mask-orc/release/xdl --run target/mask-latency.json
```

计时命令最后一行用于 Linux 上另测，按实际可用核调整编号。硬件复测默认核对归档；使用两份固定候选时，可加 `--write target/mask.json` 另存到新文件。两版均为普通 Xumi，未添加核心特例。

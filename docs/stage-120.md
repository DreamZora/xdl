# 第 120 阶段　用已有 RTL 替换 Xumi 叶模块

**已有可综合的 Verilog 或 SystemVerilog 时，可以先提取特化后的接口，再把实现接到 Xumi 父模块上。** 新增的可选工具 [`xumi_tools rtl_ip`](../xumi_tools/rtl_ip/__main__.py) 从同一次 Xumi 构建取得实例参数、引脚和行为，在输出副本里换入外部 IP。它会把原 IP 和综合后的电路分别与解释器逐拍比较。普通 `xumi` 的编译和仿真不依赖该工具。

## 从引脚开始

在仓库根运行。需要已构建的默认 `xumi`、Python 3.11+、Yosys、Icarus 和 vvp。只向这些工具提供受信任的本地 RTL。以下例子使用[已有的字节计数器](../experiments/stage120/public/legacy_bytes.v)。

```sh
d=experiments/stage120/public
python3 -m xumi_tools rtl_ip --rtl "$d/legacy_bytes.v" --module legacy_bytes -P N=4
```

没有提供 Xumi 时，`inspected` 表示 Yosys 已完成特化和端口提取。`N=4` 时两个长度输入均为 3 位，计数输出为 4 位。返回的 `ports` 列出每个引脚的方向、位宽和符号。可重复传入 `--rtl` 列出实现所需的其他模块。

## 接入一个实例

[报文计量顶层](../experiments/stage120/public/packet_meter.xum)决定是否接收；[Xumi 叶模型](../experiments/stage120/public/byte_counter.xum)用来解释每次接收后如何更新计数。顶层的参数是 W，叶实例的 N 取 W+1。下列命令只传 W，工具从 `packet_meter.u` 的实际签名取得 N，不需要手工同步第二份参数或编写 Verilog 测试台。

```sh
work=$(mktemp -d)
python3 -m experiments.stage120.public.vectors packet_meter 3 >"$work/packets.jsonl"
python3 -m xumi_tools rtl_ip "$d/packet_meter.xum" --lib "$d/byte_counter.xum" \
  -P W=3 --instance packet_meter.u --rtl "$d/legacy_bytes.v" --module legacy_bytes \
  --sim "$work/packets.jsonl" --out "$work/bound.v"
iverilog -g2001 -s packet_meter -tnull "$work/bound.v" "$d/legacy_bytes.v"
```

应返回 `status: sampled`、`samples: 136`、`parameters: {"N": 4}`。`bound.v` 保留父模块，叶模块中用具名连接实例化真正的 `legacy_bytes`，接口不增加状态或周期。**交给下游时一并提供原始 IP 文件**；`binding_line` 指向交付文件中的实例，原逻辑 RTL 的源码映射不能用于替换后的文件。

- 不给 `--instance` 时替换顶层自身。若两边顶层都叫 `Blink`，适配器自动使用 `xumi_bound_Blink`；编译时以报告中的 `top` 为准。
- 不给 `--sim` 时仅做接口与集成综合检查，返回 `checked`，没有行为结论。`--out` 仅在指定激励并通过后创建新文件，不覆盖已有文件。
- `--sim` 沿用 Xumi 的 JSONL。每行要有 `inputs`；建议给出独立的 `expect`，时序电路从第二拍起可加 `before`。解释器先核对预期，再用同一激励驱动接入后的原始 RTL 及综合结果。[回放实现](../xumi_tools/rtl_ip/replay.py)对组合电路只查稳定输出，对寄存器从首次复位沿后开始，之后每拍同时查沿前及沿后。
- 不匹配退出 1，`first` 给出从 1 开始的采样序号、相位、顶层引脚、Xumi 预期位型、外部实得值、输入和视图（`rtl` 或 `synth`）。阶段错误退出 2，包括模型自身违背向量预期、参数不符、端口错误和工具失败；外部进程超时退出 4。通过只覆盖给定输入和可见引脚。

## 接口边界

[连接实现](../xumi_tools/rtl_ip/__init__.py)读取实际 Xumi 实例路径与特化数据，不按 IP 名称赋予特殊行为。一次替换一个无子实例的 Xumi 定义；若多处实例共享该特化，直接报 `E_SCOPE` 并列出路径，避免把其他实例一起换掉。支持 `--lib`、`--library-root` 和顶层 `-P`。外部实现可以有自己的层次，必需的文件要逐一明确传入。

- 外部参数与叶模型参数同名且取同一非负整数，范围 0…2³¹−1。核对实际值，拒绝位宽截短、缺参和多参。端口按名对应，要求相同的方向、零基降序位宽和符号。使用普通字母或下划线开头的标识符。复合类型须先明确打包，双向引脚和 SV interface 不在此入口的范围。
- 只覆盖组合电路或单上升沿、同步高复位、已知二态的采样。首次输入需对时序电路复位。应用[现有单元检查](../xumi_tools/verify/formal.py)拒绝不兼容的触发沿、异步触发器、锁存器和存储单元。外部复位优先级和延迟仍须用定向激励检查；端口声明本身不足以证明这些语义。
- 这是显式接入本地 RTL 的工具。已有[目标包绑定](stage-55.md)仍负责设备选择、模型锁和原语合同。内部解释器只执行 Xumi。这里没有在核心中加载 HDL、运行厂商脚本或推断板级时序。

## 验收结果

[登记](../experiments/engineering/README.md) `9985029e`，工具冻结 `ae356c3e`，默认 Xumi 基线 `90e451d3`，Yosys 0.52、Icarus 12.0。见[复测入口](../experiments/stage120/README.md)。

| 场景 | 独立预期与真实结果 |
| --- | --- |
| [最小边界](../experiments/stage120/test_rtl_ip.py) | 5 项 CLI 测试通过。除同名 Blink 外，分别让预处理器只在原始 RTL 或综合时改错逻辑，同一向量都在第 2 组定位到正确视图 |
| [补码滤波与报文计数](../experiments/stage120/public/README.md) | 各 4 档，分别 770 组、448 拍，12 项注错全部检出并恢复。计数器 W=3 时两个版本各 33 个通用单元，含 4 位触发器；滤波器为 62 对 81 个单元，行为相同不代表代价相同 |
| [保留门控延时](../experiments/stage120/hold/README.md) | 4 档共 440 拍、436 个沿前观察。参数或引脚错误及延时、停顿复位、丢弃错误共 7 种均检出。默认档两边都是 18 位触发器、10 个组合单元 |
| [峰值记录器配对修改](../experiments/stage120/hold/edit/TASK.md) | 两份首稿各通过 1,124 拍隐藏输入。两边同样换掉两行、增加三行 Xumi，手工组另写 58 行回放脚本，工具组用 4 行命令。每组一份答案，不推断总体效率 |

最容易漏检的是双方共用的父模块。交换父模块中的净荷和包头后，两种实现错误一致，只有独立计算的预期在第 2 拍沿后检出应为 1、实际为 7。另一个反例只在 `SYNTHESIS` 分支忽略使能，原始 RTL 正确，综合网表在第 3 拍沿后得到 15 而非 1。这也是为什么要同时保存独立预期并检查交付硬件。

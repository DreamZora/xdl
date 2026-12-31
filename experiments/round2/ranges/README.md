# 第二轮 D　补码解释与数值范围

**保留为离线检查工具试验。** [预登记](../../../docs/round2-protocol.md)的 F07、F16 使用冻结修订 `be5cfb157fbe` 的五份 XDL 文件。`7eeacb4` 固定源码摘要、11 项预期与相邻反例，`3dc0b9b`、`ca42f88` 加入通用求值与工程对照，`7d48286` 归档[结果](results.json)。本轮保留显式补码扩展、位宽、舍入和限幅写法，未改变 Rust、XDL 或公开库。

## 从仓库根复测

离线单测只依赖 Python 3.10+ 标准库和仓库源码。短测与完整重放使用当前 Rust 默认 release。复现归档中的可选 ORC 路径还需 LLVM 21 和[第二份二进制](../../stage7d/README.md#7d3-进程内-orc)。

```sh
python3 -m unittest discover -s experiments/round2/ranges -t .
cargo build --release --locked
python3 -m experiments.round2.ranges --quick
python3 -m experiments.round2.ranges
cargo build --release --locked --features llvm-orc --target-dir target/8b-orc
python3 -m experiments.round2.ranges --orc target/8b-orc/release/xumi \
  --json target/ranges.json --cost target/ranges-cost.json
diff -u experiments/round2/ranges/results.json target/ranges.json
```

完整运行已分别使用默认版和可选 ORC 版。两次报告去掉 ORC 摘要与路径后相同。不同构建先区分程序摘要、输入图和硬件内容的变化。`--quick` 仍查 11 项和 16 份输出，缩短取偶检查、组合量化和定点流水重放，计时只测 3 对。

## 怎样判断

[分析器](analyze.py)读取 `--emit ir` 的指定绑定或下一状态方程。源位置指向根操作符，遇到无法处理的中间回绕会另给出该操作的位置。按显式选择的有符号或无符号整数解释同宽操作数，位与通道号另行标为无符号。只有原数最高位的重复拼接才识别为符号扩展。按区间传播加减、保留高位的切片、条件并集和已知位操作。不能判断的局部切片取全范围。精确点值仍按位求值。

- `safe` 表示在列出的前提下，数学结果的整个包络都能由目标表示。接收者还可指定更窄的合法范围。
- `counterexample` 需要代入具体输入，以无限精度保留末级加减或选择分支的结果，再对照窄化后的编码。局部寄存器反例只针对放宽后的输入集合。
- `unknown` 包括缺少中间不溢出的依据、无法识别的拼接、未支持的算子，或包络越界但没有找到确切反例。不得据此断言硬件出错。
- `intentional_wrap` 需要确切回绕点和[工程清单](trials.py)的明确意图。单独出现 `+%` 不足以推断使用者是否期望回绕。

## 工程复核

| 源位置 | 前提 | 观察 |
| --- | --- | --- |
| [Quant 第 11 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/conv/Quant.xdl#L11) | 完整 INT32 与八种通道编码 | 分子范围 −6,442,451,328～6,442,451,325，34 位安全。零偏置输入 1,431,655,765 到 1,431,655,766 跨过 33 位上界 |
| 同一位置 | [N3 固定层](../../conv/reference/README.md#f16-的中间值边界)给出的 −438,912～442,368 与通道 0～4 | 分子范围 −1,317,120～1,327,488，22 位安全。零偏置输入 349,525 到 349,526 跨过 21 位上界。不能据此缩窄完整接口 |
| [Quant 第 18 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/conv/Quant.xdl#L18) | 同一固定层，限幅前 | 取偶结果包络 −5,145～5,186，14 位安全。10,879 得 127，10,880 得 128，直接取八位会变为 −128 |
| [FixedPipe 第 34 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/dsp/FixedPipe.xdl#L34) | 放宽到任意 17 位寄存器值 | 65,471 得 511，65,472 得 512，写入十位会变为 −512 |
| 同一位置 | 有符号字节乘积再加有符号 16 位数 | 当前乘加保证 −49,024～49,151，取偶包络 −383～384，十位安全。上行的局部反例在此约束下不可达 |
| [Counter 第 7 行](../../../examples/counter/next.xum#L7) | 默认四位，允许循环计数 | 使能且未清零时 15 加 1 回到 0。另验禁用和同时清零 |
| [Writeback 第 24 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/conv/Writeback.xdl#L24) | 只知道寄存器类型 | 第 23 行第 54 列行地址加法可能回绕，返回未知 |
| 同一位置 | 有效传输的 35 × 5 个坐标 | 逐个代入合法的基址、左右块和块内下标，所有地址恰为 0～174。不能推到无效输出或任意寄存器组合 |

**F07 的反例。** [第 6 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/conv/Quant.xdl#L6)先符号扩展为 34 位。零偏置输入 0 时三种主机模型一致。输入 −128 时比例结果是 −1.5，正确取偶为 −2。主机模型若误把负数零扩展后用无限精度计算，会输出 127。如果半值总向上则输出 −1。这两项仅切换参考解释，未重新综合变异电路。

**独立判据。** [检查器](oracle.py)将量化的中间值与精确分数对照，定点流水的取偶与独立的绝对值、商余数算法对照。穷举 131,072 个局部 17 位值，保留进位后再与目标编码比较。解释器与 ORC 各重放 [Quant](../../conv/quant/README.md) 原集 14,192 组加三组卷积共 525 个结果、[FixedPipe](../../baselines/fixed.py) 原集 1,767 拍和 Counter 20 拍。解释器另用 Writeback 212 拍查地址、有效、末项和完成，含每块首项停顿。512 位输入在 ORC 返回 `E_TARGET`，未计为通过。地址只测一条对应的合法调度，控制可达性仍需独立证明。

## 成本和局限

[配对计时](timing.py)在 Python 3.14.4 进程内用同一批序列化 IR，先各预热一次，再交错执行 101 对。仅解码和核对根模块的 P50 / P95 为 2.059 / 4.803 ms，加上 11 项分析后为 8.681 / 48.550 ms。另用 `tracemalloc` 各测一次 Python 分配峰值，分别为 564,088 与 1,229,771 字节。并发工作负载下尾延迟波动明显。见[原始样本](cost.json)。未计进程启动、编译、仿真、报告序列化或外部工具，不推断端到端速度。

本目录共 610 行手写 Python，含空行与注释。其中分析器 158 行，工程用例和前提 85 行，其他为核对、计时、入口和测试。生成 XDL 零行。分析前后四个模块分别导出 SV、Verilog、字级与门级 RTLIL，16 份输出逐字节摘要一致，原内存图复查一致。未重跑综合、器件映射或 STA，未给出新的硬件资源数。

目前只分析所选组合表达式，依赖人工选择补码解释和调用前提，未推导任意反馈、不变量、未知位或跨层范围。计算范围也无法单独证明精度、舍入策略或多路选择关系。只在公开任务筛选，保留任务与独立修改试验仍待执行。

# 第 95 阶段　用局部记录保留补码意图

在现行 Xumi 工程中，给需要按补码解释的跨模块乘积加一层具名记录。保持记录到比较函数入口，在真正需要原始位型时再显式 `pack`。用默认 `xumi` 直接运行：

```sh
x=target/release/xumi
"$x" examples/signed/threshold.xum --lib examples/signed/multiply.xum --sim examples/signed/short.jsonl
"$x" examples/signed/multiply.xum --emit signature
```

[第一组输入](../examples/signed/short.jsonl)中，三位的 7 表示 −1，两位的 1 表示 +1。全积仍是 −1，五位位型为 31，故输出 `code=31, negative=1, above=0`。第二组把阈值改成五位的 30，即 −2，`above` 变为 1。记录没有改变乘法或比较运算符的规则。

## 在什么位置检查符号

[子模块](../examples/signed/multiply.xum)让 `smul` 对两个输入按各自宽度求补码全积，随即用 `Signed(raw = ...)` 包装。[父模块](../examples/signed/threshold.xum)也完整声明 `struct Signed { raw: uint[W + 2] }`。子模块签名仍以 `uint[W + 2]` 传输位型，另以 `layout` 保留记录名、字段名、起点和位宽。编译器逐项核对，再允许父模块的 `result: Signed` 接收乘积。

父模块的纯函数 `greater(a: Signed, b: Signed)` 仅接受这类记录。异号时，第二个数为负即第一个数更大；同号时按位型做无符号比较即可。符号规则由这段明确的比较定义。若工程把错误的输入包装成同一记录，或用 `.raw`、`pack` 去掉记录后按无符号比较，编译器无法猜测意图。外部 RTL 和 JSON 调用者也应按约定位型提供输入。

## 故障、恢复和生成电路

[预登记](../experiments/stage95/packed/README.md)为 `703c443d`，示例为 `2f7f1e23`。默认 W=3 下，每次只改一处。七次类型错误都报 `E_TYPE`。位置在 `threshold.xum` 中：

| 改动 | 首错位置（行:列） |
| --- | --- |
| 用同宽 uint 接乘积 | 14:35 |
| 仅在子模块换记录名或字段名 | 各 14:30 |
| 直接把记录送至位型输出 | 15:18 |
| 把同宽 uint 阈值或裸数 0 送进函数 | 各 17:35 |
| 改用 `result > 0` | 17:26 |

改成 `pack(result) > limit` 可以编译，却在第一个输入把 `above` 判为 1；解释器报告 `E_MISMATCH`，指向 17:32 的比较。退回正确版本后仅重建顶层。七次类型错误撤回都复用两份定义和原执行计划。两侧一起把记录改名为 `Product` 则重建两个模块，回退后恢复原产物。各次检查都对照干净构建，包括诊断或仿真轨迹、四格式、IR 和来源映射。

[实测记录](../experiments/stage95/packed/results.json)来自第 103 阶段 `7348fd8b` 的静态候选。两种接法各检查 1,676 组输入。W=1、3 穷举全部三项输入，其余三档对样本和阈值各取七个边界值，系数均遍历 −2 至 1。解释器和四种硬件输出综合前后全部符合整数预期。用 Yosys 0.52 的 `synth -flatten -noabc` 计数，用 Icarus 12.0 回放，RTLIL 先转成 Verilog。

| W | 每版输入 | Verilog、SV、字级 RTLIL 组合单元 | 组合级数（uint → 记录） | 门级 RTLIL 组合单元 / 级数 |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 64 | 30 | 13 → 13 | 16 / 9 |
| 3 | 1,024 | 60 | 17 → 16 | 37 / 14 |
| 17 | 196 | 317 | 31 → 30 | 213 / 19 |
| 65 | 196 | 1,223 | 41 → 40 | 833 / 24 |
| 129 | 196 | 2,436 | 46 → 45 | 1,663 / 27 |

各档只改变记录包装，乘积和判定逻辑相同。相同输出路径上的组合单元数均相等，无触发器。通用单元层数不能代替布局后时序。结果限于已知输入和两位系数，不能由此认定其他位宽或部分未知值的行为。原始结果和[复测命令](../experiments/stage95/packed/README.md#复测)可直接与指定程序比对。

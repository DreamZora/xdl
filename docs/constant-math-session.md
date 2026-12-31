# 同名函数与编译期计算的增量复核

**需要编译期位宽时写 `$bits(P)`。** 模块内新增一个 `fn bits`，就会改变原来 `bits(P)` 的含义。带前缀的调用不受影响。若将同名用户函数用于 `const`，即使实参是常量也会被拒绝。库简称是另一种用途。下面的工程直接写 `import std.bits`，再以 `bits.mask_merge` 例化普通 Xumi 组件。

## 不改接口，只在叶模块加两个函数

[顶层](../experiments/constant_math/session/top.xum)以 `32 / (2 * 2)` 指定 8 位数据。掩码数值为 `$floor_div(N, 4)`，叶模块参数 P 为 `$ceil_div(N, 4)`。32 位输出的高字节是输入与掩码按位相与的结果；低三个字节依次来自表头的表达式。对照的[原文件](../experiments/constant_math/session/tag.xum)和[编辑稿](../experiments/constant_math/session/named/tag.xum)只差两行函数声明。用户函数分别执行加一和相加，特意与编译期操作产生不同结果。

| N | 掩码 / P | 同名函数 | `$bits(P)` | `bits(P)` | `exact_div(P, 2)` |
| ---: | ---: | --- | ---: | ---: | ---: |
| 13 | 3 / 4 | 无 | 3 | 3 | 2 |
| 13 | 3 / 4 | 有 | 3 | 5 | 6 |
| 29 | 7 / 8 | 有 | 4 | 9 | 10 |
| 29 | 7 / 8 | 无 | 4 | 4 | 4 |

使用 `dcddd728` 的编译器，按[预先登记](../experiments/constant_math/session/README.md) `4c928415` 分别用解释器与 LLVM ORC 运行[两种构建的定向回归](../tests/constant_sessions.rs)。每个引擎 11 份 V1 请求，在一个常驻进程中顺序执行，再与每次启动新进程的结果逐一比较。7 份有效请求分别核对输入 0、5、255 的完整轨迹、实际引擎、特化参数、接口、IR、库来源及四种硬件文本和映射。三处调用的源区间能分别截取 `$bits`、`bits` 和 `exact_div`。两种 RTL 的映射都指向对应导出信号。

初次构建产生三个定义。引入或撤回函数、更换 N 时，重新构建叶模块和顶层，复用独立的 8 位 `mask_merge` 特化。撤回全部编辑后，源码图、映射和四种输出与第一次相同。重复相同请求或在连续四次编译失败后恢复原请求，均复用上一次成功的仿真计划。

## 诊断和硬件

注错时 N=13。前三行在叶模块里操作，诊断带 `top.labels`、P=4 和调用点 `top.xum:6:10`。漏库时尚未绑定叶模块。位置是从 1 开始的行、列。

| 故障 | 首诊位置 | 结果 |
| --- | --- | --- |
| 在函数声明前插入 `const T = bits(P)` | `tag.xum:2:15`，`bits` | `E_CONST` |
| 用 `P / 3` 代替 `$bits(P)` | `tag.xum:4:28`，`/` | `E_DIV`，4 除以 3 有余数 |
| 传入 `$ceil_div(data, 2)` | `tag.xum:4:36`，`data` | `E_CONST` |
| 去掉标准库根 | `top.xum:1:8`，`std.bits` | `E_IMPORT` |

[硬件回放](../experiments/constant_math/session/hardware.py)将两版叶模块交替保存到同一路径，按表中顺序切换四个状态，再恢复首行。四次切换都拒绝上次的 `netmap`（`E_STALE_MAP`）。五次有效映射各与实际四份文件联合核验。对四个不同状态，分别穷举 256 个二态输入，双 RTL 与两级 RTLIL 综合前后共 32 路、8,192 次输出观察。Icarus 按各自语言模式先解析设计再加载测试台，RTLIL 由 Yosys 转为 Verilog。读入后执行 `proc`，四路均无除法或取模单元。经 `synth -flatten -noabc`，每份均为纯连线和常量，无组合单元或触发器。此结果依赖掩码和函数实参都是常量，不能外推到动态数据运算。

## 从仓库根复测

使用 Rust 1.99.0、Python 3.11+、Icarus 12.0、Yosys 0.52。选装 ORC 的定向测试另需 LLVM 21。本例的两种 `cargo test` 按顺序运行，避免并发换用不同特性的同名可执行文件。

```sh
cargo test --locked --test constant_sessions
cargo test --locked --features llvm-orc --test constant_sessions
cargo build --release --locked --bin xumi
d=experiments/constant_math/session
target/release/xumi "$d/top.xum" --lib "$d/tag.xum" --library-root stdlib --sim "$d/inputs.jsonl"
python3 -m experiments.constant_math.session.hardware --compiler target/release/xumi
```

# 52 旧源码兼容性

在[固定清单](../experiments/stage52compat/inputs.txt)和[命名矩阵](../experiments/stage52compat/names.py)内，启用具名数据、纯函数、静态生成和方向接口后，没有发现原本能编译的输入被拒绝或产物变化。对照为 `11fcf93` 的打包默认程序与 `24df2ba` 的 `experimental-native` 程序，见[程序及输出摘要](../experiments/stage52compat/results.json)。

在默认启用后的 `fe62677` 上，用同一旧版再次逐项比对，全部九组摘要与冻结版一致。默认程序 SHA-256 为 `9078f48ce924d5e114022fc49b3306da47f8672c94588b3d9a9b95bd9ecd2d92`。

| 检查 | 实测 |
| --- | --- |
| 旧版全部 31 份工程清单 | 源清单、签名、IR、时序、SV、Verilog、RTLIL、门级、RTL 映射和网表映射均逐字节一致 |
| 清单内 13 组测试 | 9 组隐式沿共 419 个样本，4 组显式事件共 47 个事件，解释器完整回复一致 |
| 404 份可单独作顶层的输入，含清单中显式列出的依赖 | 源清单、签名、IR、时序均一致。403 份四种硬件输出一致。[双沿样例](../examples/clocks/both.xum)两版都以 `E_TARGET` 拒绝常规综合输出 |
| 16 种标识符 × 20 个位置 | 320 例十种产物一致。覆盖 `fn`、`return`、`struct`、`enum`、`pack`、`enum_valid`、`interface`、`sink`、`source`、`for`、四个移位或重复函数名、两个乘法函数名 |
| `if` 和 `else` × 20 个位置 | 作为逻辑库键的两例仍通过，其余 38 例仍以 `E_NAME` 拒绝 |

首次筛查把旧树 518 份 Xumi 文件逐一用作顶层。404 份通过，另 114 份含库索引、缺依赖或镜像的输入、负例和历史语法草案。两版对这 114 份均拒绝，只有六份 `clocked.xum` 的诊断变化。比如 [Blink 第 11 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/blink/clocked.xdl#L11) 的 `if tick` 原报 `E_SYNTAX`，静态展开识别 `if` 后报 `E_CONST`，信号不能作展开条件。固定复测保留这六项，未收录其余 108 项。各组有重叠，不能相加视作独立工程数。

## 从仓库根复测

```sh
python3 -m unittest discover -s experiments/stage52compat -t .
cargo build --release --locked --bin xumi
python3 -m experiments.stage52compat --compiler target/release/xumi --compare
```

单测离线核查清单和命名位置。完整复测用独立 V1 进程逐项校验结果，再按固定顺序对输入名和完整回复的 SHA-256 做分组摘要。只需当前默认编译器。若另外持有 `11fcf93` 编译器，加 `--baseline "$old"` 可定位第一处字节差异。六份历史草案单独检查两版的错误码。复测不执行外部综合、物理实现或硬件仿真。

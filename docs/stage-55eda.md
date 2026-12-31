# 55d　原生扩展的双 RTL 与独立数字验证

同一个 `xumi` 只需顶层源码和明确指定的包目录就能生成普通 RTL。加 `--device` 可导出绑定后的物理实例，或检查绑定后运行 Xumi 行为模型。**物理仿真需单独执行。** 在下面的错沿试验中，解释器 192 个事件全部符合 Xumi 预期，外部数字模型却有 48 个事件给出错误值。

```sh
xumi=target/release/xumi
set -- examples/stage54bind/Bank.xum --extension examples/stage54bind/local \
  --extension extensions/ice40/register
"$xumi" "$@" --emit v
"$xumi" "$@" --device ice40 --emit sv
"$xumi" "$@" --device ice40 --emit binding
```

## 各层检查了什么

- [原生测试](../experiments/stage55eda/__main__.py)单独以 `PATH=/nonexistent` 启动候选程序，不传外部 `--model`。每组分别跑 `--sim` 和 `--device … --sim`，核对完整逻辑轨迹、实际引擎和验证范围提示。绑定报告必须明确 `simulation=xumi`、`physical_verification=not_run`。同时比对自动和逐项 `--select` 的结果。
- [第 54 阶段对照](../experiments/stage55eda/reference.py)用同一候选生成逻辑设计，再由 Python 绑定并另验外部模型。把这次生成的锁传给原生 `--extension-lock`。核对包、源码、参数、控制、引脚、实例与时钟，按报告行号反查双 RTL 的物理单元和 Xumi 来源注释。七组配置的普通及绑定后 Verilog 分别与 Python 流程的 `model.v`、`bound.v` 逐字节相同。
- [外部验收](../experiments/stage55eda/hardware.py)先用 Icarus 按 Verilog 2001 或 SystemVerilog 2012 解析设计文件，此步允许外部单元未定义。正式回放用 2012 模式加载测试台和所需模型。普通 RTL 对照独立预期，绑定后两种 RTL 和 Python 绑定的 Verilog 另经 Yosys 分别综合、`check -assert`、读取实际连接并回放综合网表。下表列出三路一致的观测，不把相同输入重复计数。

## 三个工程，四组正常配置

| 顶层与设备 | 独立数字预期 | 综合网表 |
| --- | --- | --- |
| [Bank](../examples/stage54bind/Bank.xum)，`lab` | 48 拍，47 次沿前及 48 次沿后，核对两路状态、授权与 8×8 乘积。每路 16/16 组控制组合正确 | 从两路父实例分别追至 LabReg，另验 LabGate 输入位序 |
| [同一 Bank](stage-54bind.md)，`ice40` | 保留两个包目录，只改设备，全部轨迹一致 | `synth_ice40 -noabc -noabc9` 得 2 个 SB_DFFESR、221 个 SB_LUT4、10 个 SB_CARRY |
| [Braid](../examples/stage54local/Braid.xum)，`loom4` | [交织器](stage-54local.md)两组 4 位数据和交换位共 512/512 | LaneSwitch 的 17 个引脚位，内部 8 个一位选择器 |
| [StatusMux](../examples/stage54other/StatusMux.xum)，`xc7` | [选择器](stage-54other.md)按索引取位，64/64 | `synth_xilinx` 得 1 个 LUT6，核对 INIT 和全部连接 |

## 哪些错接会被漏掉

只修改临时包。下列前三组与正常配置共用顶层和输入。逻辑解释与普通双 RTL 均保持正确，绑定后的 RTL 与综合网表暴露相同结果。

| 注入 | 第 54 阶段叶验证 | 独立观测 |
| --- | --- | --- |
| iCE40 的 E 从 `enable \| rst` 改为 `enable` | `E_SIM` | 每路 2/16 组错误。旧值 1、复位有效、使能关闭时，两种数据都未清零。综合剩 219 个 SB_LUT4 |
| Loom 交换等宽 P、Q | `E_SIM` | 480/512 组错误。第一处 `a=1,b=0,swap=0`，应为 1，实为 2。两路相等的 32 组看不出来 |
| XC7 同时互换 I1 与 I2、I4 与 I5 | 通过 | 64/64 组功能仍相同，但读取网表发现四个输入端点偏离原定连接 |

另取[下降沿样例](../experiments/stage54bind/boundaries.py)，两位寄存器在低有效同步复位时写入 3，时钟未声明周期，报告为 `unconstrained`。[显式事件](../experiments/stage55eda/edges.py)对 32 组旧值、复位和数据组合分别预装并采样，在停钟低电平改变输入，再观察上升、下降沿。只把物理模型改成上升沿后，带原锁的命令报 `E_LOCK`，Python 叶验证报 `E_SIM`。去锁后按变更输入重跑 `--device lab --events -`，Xumi 轨迹仍为 192/192。[外部测试台](../experiments/stage55eda/probe.sv)在双 RTL 综合前后均查到 48/192 处差异，首差在第 2 个事件，应仍未知却变为 0。恢复模型和锁后差异归零。

## 从仓库根复测

需 Python 3.11+。离线单测复核[归档](../experiments/stage55eda/results.json)与当前源码、包、模型摘要和预期。完整重放还需可信包、Icarus 12.0、Yosys 0.52 和包指定摘要的 iCE40、Xilinx 数字模型。本次归档候选 SHA-256 前缀 `4c4ff0abd8fb`。未做布局布线、时序、实板、JIT 或性能测量。

```sh
python3 -m unittest discover -s experiments/stage55eda -t .
cargo build --locked --release --bin xumi
work=$(mktemp -d)
python3 -m experiments.stage55eda --compiler target/release/xumi --out "$work/eda" --compare
```

`--models DIR` 指向含 `ice40/cells_sim.v` 与 `xilinx/cells_sim.v` 的目录，默认 `${XUMI_ICE_ROOT:-/usr}/share/yosys`。由外部实验读取。指定 `--out` 时需用新目录，保留各路径独立文件与报告。省略时用临时目录。`--compare` 仅对编译器摘要变化发出提示，其他归档字段必须逐项相同。

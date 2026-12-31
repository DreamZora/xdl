# 54c　同一逻辑工程的双路寄存器与组合门

[Bank.xum](../../examples/stage54bind/Bank.xum) 通过 `local.cells.logic` 调用两个共享定义的 `Lane.stage`，每个实例有一个状态位。组合门取两路寄存器的值，仅当左 1、右 0 时输出 1。普通乘法模块不提供绑定。切换[本地包](../../examples/stage54bind/local/package.toml)与 [iCE40 包](../../extensions/ice40/register/package.toml)后，乘法、实例连接和采样点保持不变。

## 从仓库根复测

离线检查需要 Python 3.11+。它会检查[归档](results.json)中的输入摘要、源码实例、控制组合覆盖、实际 LUT 引脚和故障清单。重新测量另需 Rust release、Icarus、Yosys 和包中锁定摘要的可信数字模型。

```sh
python3 -m experiments.stage54bind --check
python3 -m unittest experiments.stage54bind.test_controls && python3 -B -m experiments.evidence_audit experiments.stage54bind.test_results

cargo build --locked --release --bin xumi
python3 -m experiments.stage54bind --compiler target/release/xumi \
  --ice40 "$XUMI_ICE_ROOT/share/yosys/ice40/cells_sim.v" --json target/stage54bind.json
```

令 `XUMI_ICE_ROOT` 指向 Yosys 安装前缀。若 Yosys 与模型分开安装，直接给 `--ice40` 传模型的绝对路径。归档使用 Yosys 0.52、Icarus 12.0。全量命令调用 `python3 -m xumi_tools bind`，自动选择与显式 `--select` 的 `bound.v` 逐字节对照。仅显式请求 `--verify` 时执行叶级 Icarus 验证，每个寄存器定义穷举 16 组，组合门穷举 4 组。工程回放另外显式连接所有引脚，设置 `NO_ICE40_DEFAULT_ASSIGNMENTS`，不依赖悬空输入的默认电平。

## 怎样判错

[独立轨迹](./__init__.py)用三拍检查一组控制。第一拍同时复位，第二拍装入左右互补的旧值，第三拍给出同一复位和互补的使能与数据。每路都覆盖 `8×旧值 + 4×复位 + 2×使能 + 数据` 的 0～15 号组合。先核对旧值覆盖，再核对结果。每次工程回放检查 47 个沿前和 48 个沿后观察点，首沿前状态没有统一约定，不作为通过项。逐点检查两路状态、组合门和 8×8 无符号乘积，乘法只覆盖轨迹中的 48 对输入。

| 实现 | 左路、右路各自通过 | 综合后每路 | 全工程 LUT4 / DFFESR / CARRY |
| --- | --- | --- | --- |
| 普通 Xumi 解释与原始 Verilog | 16/16 | 未测 | 未测 |
| 本地 LabReg 与 LabGate | 16/16 | 未测 | 未测 |
| iCE40 直连使能的反例 | 14/16 | 14/16 | 219 / 2 / 10 |
| iCE40 复位打开使能 | 16/16 | 16/16 | 221 / 2 / 10 |

直连反例在临时副本中把 `E = enable | rst` 改为 `E = enable`。先静态导出做独立反例回放，再显式验证并要求 `E_SIM`。旧状态为 1、复位为 1、使能为 0 的第 12 和 13 号组合均保持了旧值。补偿各用一个 LUT4。[映射检查](mapping.py)读取 `synth_ice40 -noabc -noabc9` 的 JSON，追到 C、R、D、Q 和 E 驱动，对实际位连接穷举两路补偿与组合门真值表。Icarus 随后重放综合后的 Verilog。结果限数字模型与该综合流程，未做布局、时序或实板测量。

另将顶层及左右实例改为 `Rewired.first`、`Rewired.second`，重新查调用点、时钟、引脚与导出路径。额外工程 `Contrast` 引入另一个也叫 `SampleReg` 的模块，在内部取反数据、调用处再取反。核对未选模块的 Verilog 全文和实际输出，避免按裸模块名误替换。[故障矩阵](faults.py)还会在临时副本上检查歧义、参数、极性、位序、额外一拍和缺模型等诊断，并在相同输出路径复测修复。连同直连反例共 24 项，均单列拒绝原因。

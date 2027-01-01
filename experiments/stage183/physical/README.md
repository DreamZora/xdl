# 两家器件、同一组审计沿

[整机审计叶](../audit.xum)与[握手夹具](receipt_meter.xum)共 5 位寄存器。只核对这个子设计，不推断整机已布线。[原生位流](native-plan.md)和[外部对照](plan.md)独立验收。两家均无板卡，烧写、上电和电气行为为 `not_run`。

[首次实测](results.md)：24 份原生镜像均通过独立解码和逐沿回放，18 次错配均在第 5 拍检出。GateMate 的路由时延不完整，不能据此判定频率达标。

[复合弧复验](composite.md)：在镜像与布局均未改变的情况下，GateMate 的 4 条同钟数据路径都可估算，输入路径仍缺时延。

## 单个 Xumi 生产镜像

从仓库根运行，假设 `DATA_ROOT` 指向已解包的[器件数据根](../../../.github/targets/README.md#原生镜像的数据与解码判据)。每个器件目录只需 `device.json`、`switches.bin`。生产清单 [build.toml](build.toml) 与[仿真清单](xumi.toml)只差测试向量。

```sh
d=experiments/stage183/physical
out=$(mktemp -d)
xumi implement "$d/build.toml" --device-data "$DATA_ROOT/hx8k-ct256" \
  --pins "$d/hx8k.json" --seed 1 --out "$out/hx8k"
xumi implement "$d/build.toml" --device-data "$DATA_ROOT/ccgm1a1-fbga324" \
  --pins "$d/ccgm1a1.json" --seed 1 --out "$out/ccgm1a1"
```

分别取得 `image.bit`、`circuit.json`、`layout.json` 与 `report.json`。生成成功只说明取得实现产物；是否正确按下方独立解码和行为回放判断。原生时序为 `not_verified`，不借外部实现的频率估计作证。

原生仿真不需要任何器件数据：

```sh
xumi project "$d/xumi.toml" --summary
xumi "$d/receipt_meter.xum" --lib "$d/../audit.xum" --timing "$d/period.xumt" --sim "$d/commits.jsonl"
```

静态 ORC 版在第二条命令加 `--engine orc`。[独立账目](commits.jsonl)与[测试台](bench.v)按同一组输入分别核对：每个上升沿前后观察挂起位与计数，首次复位前除外。34 拍共 67 个观察点，第 22 拍计数归零，第 26 拍复位取消待记项，最后四拍计数为 2。

## 用 Actions 复验

候选冻结后在 [Boardless FPGA cross-checks](../../../.github/targets/README.md) 选择 `scope=183`。每家各一个作业，`part` 分别为 `hx8k` 和 `ccgm1a1`。宿主入口：

```sh
python3 -B -m experiments.stage183.physical "$XUMI" "$part" --out "$RUNNER_TEMP/evidence/stage183"
```

1. 先在无仓库、无 Python、无 EDA 的环境执行 Xumi 解释仿真。另传 `--jit` 可核对静态 ORC 的同一组输出。
2. 各用种子 1、7、41，逐次隔离生产原稿、每笔加 3、仅调换两个计数引脚、撤销重建四份原生镜像。检查生产环境只有程序及运行库、必要工程输入、引脚和两份器件数据；错封装、重复引脚、缺少审计叶均应失败且不交付。
3. 在空目录用 [IceStorm](../../stage175/native/verify.py) 或 [Peppercorn](../../stage181/native/check.py) 解码原生镜像；除位流外只交接引脚、接口与测试台。恢复实际连接后用 Icarus 逐拍回放。改逻辑或换脚后，旧预期须在第 5 拍沿后检出对应差异；撤回后恢复原镜像与行为。另将实际配置、引脚和寄存器位置与[实现报告和路由图](../../stage175/native/layout.py)逐项核对，拒绝混用报告。
4. 额外运行下述外部参考实现。分别判定，原生任一项失败，继续运行其他独立项并保留首错。查看 `summary.json` 里的状态、耗时和同名路径的逐项回执。原始材料分别保存在 `native/种子/变体/` 与 `reference/种子/`；缺失前置产物的项记为 `not_run`，整个作业不通过。

## 外部参考实现的边界

`xumi physical plan` 预检，`xumi physical crosscheck` 显式授权执行。两组都使用与原生相同的 10 个引脚以及 100 ns 周期。

- HX8K-CT256：按[独立扩展](hx8k/package.toml)指定工程、[PCF](hx8k.pcf)和台架。沿用[第 175 阶段](../../stage175/README.md)的工具、原始模型和配置恢复。用 IceStorm 的管脚表逐位核对布线位置和实际输入输出。
- CCGM1A1-FBGA324：使用[第 181 阶段包](../../../extensions/gatemate/ccgm1a1/package.toml)及[本题 CCF](ccgm1a1.ccf)。位置参考[上游示例](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/010-counter-rst/evb.ccf)，数字夹具不作真实板卡接线说明。按[时钟与数据端点](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/delay.cc#L615-L635)核对 CPE 寄存器。

映射、布线、恢复配置的模型分别检查 67 个观察点。错封装、缺模型、错时钟、损坏镜像、跨种子报告和调换复位引脚均须被拒绝；恢复后重建原稿。另用删弧反例检查寄存器时序判据。外部镜像的配置恢复依赖原布线图，记为 `external_only`；时序仅估计同域建立，不含保持、外部 I/O 或签核。

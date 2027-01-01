# 两家器件、同一组审计沿

复验的是[整机审计叶](../audit.xum)和[握手夹具](receipt_meter.xum)，合计 5 位状态。完整合同见[预登记](plan.md)。本目录的外部实现只作独立对照，不能计入 [Xumi 自研位流验收](../../through183/README.md#原生位流追加登记)。

从仓库根运行原生仿真：

```sh
d=experiments/stage183/physical
xumi project "$d/xumi.toml" --summary
xumi "$d/receipt_meter.xum" --lib "$d/../audit.xum" --timing "$d/period.xumt" --sim "$d/commits.jsonl"
```

静态 ORC 版在第二条命令加 `--engine orc`。[独立账目](commits.jsonl)与[测试台](bench.v)按同一组输入分别核对：每个上升沿前后观察挂起位与计数，首次复位前除外。34 拍共 67 个观察点，第 22 拍计数归零，第 26 拍复位取消待记项，最后四拍计数为 2。

## 冻结后在 Actions 运行外部对照

[Boardless FPGA checks](../../../.github/targets/README.md) 选择 `scope=183`。两组各自从空目录出发，按封装、固定引脚和 100 ns 周期分别调用 `xumi physical plan`、`xumi physical crosscheck`，只在后者显式授权外部工具。宿主入口如下，器件、工作目录和程序路径由对应的作业传入：

```sh
python3 -B -m experiments.stage183.physical "$XUMI" "$part" --out "$RUNNER_TEMP/evidence/stage183"
```

- `hx8k`：HX8K-CT256，按[独立扩展](hx8k/package.toml)指定工程、[PCF](hx8k.pcf)和台架。继承[第 175 阶段](../../stage175/README.md)的工具、原始模型、配置恢复和只读数据，不复用其顶层或预期。用 IceStorm 的管脚表逐位核对布线位置和实际输入输出。
- `ccgm1a1`：CCGM1A1-FBGA324，使用[第 181 阶段包](../../../extensions/gatemate/ccgm1a1/package.toml)及[本题 CCF](ccgm1a1.ccf)。位置参考[上游示例](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/010-counter-rst/evb.ccf)，数字夹具不作真实板卡接线说明。按[时钟与数据端点](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/delay.cc#L615-L635)核对 CPE 寄存器。

两个作业都先在无仓库、无 Python、无 EDA 的环境执行 Xumi 解释仿真；如额外指定 `--jit`，也核对该程序的静态 ORC 结果。外部对照再显式挂载工具和数据，逐种子 1、7、41 保存计划、回执、网表、实际时序、位流及回放结果。映射后、布线后、解码后均须满足原来的 67 个观察点。解码恢复配置沿用原布线图，不能推断已独立还原互连。建立时间为同域估计，不作时序签核。保持、外部 I/O、实板烧写、上电和电气行为均未测。

`summary.json` 仅在两类输入错误（错封装、缺模型）、错时钟、损坏镜像、跨种子报告和调换复位引脚均被拒绝，且原稿重建通过后写入。检查每个在用寄存器的时序弧，并另以删弧反例核对判据。各器件作业单独出结果。

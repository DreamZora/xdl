# 时钟关系与派生时钟专项

## 预登记

在 [9b 单独 PLL](stage-9b.md) 和 [10a 实际网表 STA](stage-10.md) 基础上，用 [8c EventBridge](../examples/storage/event.xum) 验证双向跨时钟数据路径。工程适配器读取 Rust 的真实时序绑定与映射，不更改 Xumi 语法。源域采上升沿、目的域采下降沿。同步链的一级和二级分别定位到实际 D 和 Q 引脚。

| 工程关系 | 时钟与预期 |
| --- | --- |
| 未知 | 两个独立 100 MHz 输入。保留两个主钟，不生成切断命令。双向一级和二级路径的最小、最大检查均须可见。明确保留未决状态，即使工具给出正裕量也不确认相位 |
| 显式异步 | 同一份双主钟工程。只有给出独立理由、发射和接收位置的两个请求与应答一级路径允许豁免。保留二级以及其他未豁免的检查。异步声明本身不产生全局假路径 |
| 二分频 | 同一个 100 MHz 源直接驱动源域和外部二分频触发器，其 Q 驱动目的域。目的端 50 MHz 作为频率要求。期望一个主钟、一个周期 20 ns 的派生钟，保留双向一级及二级检查。交叉检查实际边沿与建立、保持参考沿 |

独立检查 Q → D 物理连接及两端时钟极性，核对约束源位置、波形、端点和 OpenSTA 2.0.17 实际路径。重复建钟、错源、倍率冲突、声明不全和扩大豁免范围要能被拒绝。对同频未知关系另做故意切断的工具反例。使用 IHP SG13G2 典型角测量单元级路径。恢复与移除、模拟亚稳态、寄生提取和物理签核另验。

## 实现和结论

**两种映射各核对 16 个候选检查。** 未知关系保留全部 16 个并记录 `unresolved=true`。显式异步关系只扣除指定 4 个，其他 12 个仍由工具返回。二分频场景保留全部 16 个。六种错误约束都在两份网表上实际运行并被识别。[归档](../experiments/constraints/relations/results.json)记录声明、逻辑链、物理单元、波形、SDC、逐对参考沿与裕量以及完整日志摘要。

- [两路 100 MHz](../experiments/constraints/relations/inputs.xumt)和 [100 MHz 与 50 MHz](../experiments/constraints/relations/divided.xumt)均由 Rust 读取，检查 `--emit timing` 与 `--emit netmap` 对应，并以 `--verify-map` 对照 Verilog、直接 RTLIL。只改时序文件，硬件两份输出都与原先逐字节相同。L0 中仍为 `clock_relations=unverified`、`sta=not_run`。关系来自[显式工程场景](../experiments/constraints/relations/scenarios.toml)。缺字段、来源错位、不同波形、扩大端点集合都要拒绝。
- [板级适配器](../experiments/constraints/relations/mapping.py)核对两种接线。[独立输入](../experiments/constraints/relations/inputs.v)直达桥两端。[分频板](../experiments/constraints/relations/divided.v)用 `sg13g2_dfrbpq_1` 的 Q 经过反相器反馈到 D，并检查 CLK、Q、复位和接收端的实际位号。用同一 Liberty 生成单元逻辑模型后，Icarus 在两份映射上各测 8 个源上升沿。复位释放后，派生钟上升沿是 15、35、55、75 ns，下降沿是 25、45、65、85 ns。
- 物理映射逐位核对请求、应答、写端就绪、读端就绪四条链。每条链分别看跨域至第一级、同域第一级至第二级的最小和最大检查。按实际 Q 位和必要的缓冲器回溯，两份网表不能复用单元名。例如请求的三枚触发器，Verilog 为 `g66 → g67 → g68`，RTLIL 为 `g67 → g68 → g69`。逐寄存器证明源端 CLK 直连或同相，目标端 CLK 经反相，对应 Xumi 的下降沿。检查两级 `ASYNC_REG` 标记。
- [生成与读回](../experiments/constraints/relations/analyze.py)按每对引脚分别查询，核对发射和捕获时钟、相位、边沿间隔、检查类型和实际 Q、D。派生时钟创建在 `divider/Q`，源引脚为 `divider/CLK`。工具输出的 `clk_dst'` 是目标网表经过反相的有效上升沿。举例说，请求的第二级在 10 ns 发射，同沿检查保持，30 ns 检查建立。

| 请求链，典型角 | 一级 min / max 裕量，ns | 二级 min / max 裕量，ns |
| --- | ---: | ---: |
| 同频未知 | 5.233604 / 4.662515 | 0.190167 / 9.727248 |
| 审阅后的异步 | 明确豁免 | 0.190167 / 9.727248 |
| 二分频 | 0.233605 / 9.662516 | 0.190166 / 19.727245 |

未知关系的裕量只是工具在给定波形上的计算值，不能用来确认板上相位。异步场景中的就绪交叉仍待单独物理约束审阅。这里只验收上述逻辑端点对，未对全部内部支路、未约束的外部数据端口、异步复位检查或 CDC 可靠性作覆盖声明。

## 生效反例

每个场景使用独立进程。如下各例中 OpenSTA 2.0.17 都以状态 0 退出。

| 注入 | 观测 | 判定 |
| --- | --- | --- |
| 未知关系直接分异步组 | 只剩 8 项 | 本应保留 16 项 |
| 已审阅两条路径后再切整组 | 只剩 8 项 | 额外漏掉写端、读端就绪的 4 项 |
| 将例外发射端 CLK 换为 Q | 两条警告，16 项仍在 | Q 可用于查询路径，但本版本不接受它作为这里的 `set_false_path -from` 起点 |
| 把请求例外扩大到第二级 | 只剩 10 项 | 本地建立、保持不得豁免 |
| 在派生钟位置再建同名同波形主钟 | 16 项都有，20 ns 也正确 | `(generated)` 标志消失，实际关系被覆盖 |
| 分频比从 2 改为 4 | 工具回读周期 40 ns | 违反 20 ns 接收端要求 |

## 复测

需要 Python 3.11+、Rust release 编译器、Yosys 0.52 和同版 `yosys-abc`、Icarus 12、OpenSTA 2.0.17。按 [SG13G2 模型准备步骤](../experiments/sta_probe/ihp/README.md#复现)放置 `sg13g2_stdcell_typ_1p20V_25C.lib`。运行前核对原文件摘要。以下 `libs` 为其所在目录。

```sh
python3 -m unittest discover -s experiments/constraints/relations -t .
python3 -m experiments.constraints.relations --compiler target/release/xumi --libs "$libs" --compare
```

首条命令离线检查报告与五组输入、范围和端点反例。第二条将工程输入和 `v/`、`rtlil/` 两路网表、SDC、Tcl、完整日志放在输出的 `target/clock-relations/run-*` 目录。每路三份审阅场景加六项故障，共 18 次 OpenSTA。显式 `--compare` 复核归档，允许本地重新构建的编译器二进制摘要不同，其输出仍须一致。未启用比较时仍核对全部行为判据。

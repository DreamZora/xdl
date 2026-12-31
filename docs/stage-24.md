# 第 24 阶段　双域同步路径与派生钟

## 验收前登记

[F06 的单钟边界](stage-15.md) 保持原判据。新入口 `python3 -m xumi_tools.clockpaths` 在工程层从 Rust 的时钟、域和两级同步链出发，检查实际映射、派生钟和时序例外。只对明确列出的路径给结论。沿用 [P0](stage-clock-relations.md) 中的 OpenSTA 反例，不在核心或适配器中按工程名判定语义。

1. 用 [LevelBridge](../examples/clocks/level.xum) 和 [EventBridge](../examples/storage/event.xum) 分别检查一条、四条跨域链。每条包括源 Q 到第一级 D、第一级 Q 到第二级 D 的 min 和 max。用网表中的实际位、ASYNC_REG、CLK 反相数确认上升沿和下降沿。补测非对称波形和时钟收紧，记录真实负裕量。
2. 明确区分未知关系、审阅后的异步一级例外和外接二分频板。未知时不得擅自切断。异步只接受有理由、具名、首级的豁免，第二级不允许豁免。二分频只有一个主钟，用实际分频触发器和反相反馈，并通过事件仿真复核分频沿。逐对查询 OpenSTA，检查派生身份、实际参考沿、端点、建立和保持。
3. 在实际设计上注入反例，检查错沿、整组误切、第二级误切、同周期主钟覆盖派生钟、错误分频比、缺失或过期输入。与第 20b 阶段的逻辑库导入联合复测一组。旧系统范围外的结果单列。
4. 本次只查所选寄存器路径。单独列出未分析的 I/O、复位、亚稳态、物理布线和厂商工具。不能由查询成功推出跨域协议可靠、时钟相位已知或全设计时序收敛。

## 在工程中使用

[工程工具](../extensions/ihp/sg13g2/engine/clockpaths/__main__.py)直接接收 Xumi 顶层源码，支持重复传 `--library 键=库文件`、`--lib 文件`、`-P 名称=值` 和 `--timing 文件`。两个主钟的要求由 Rust 读取。另用 `--relation` 选择工程时钟关系。工具根据展开后的实例和实际同步链选取引脚，不接受任意 Tcl。

从仓库根运行。需要 Python 3.11+、Rust Xumi、Yosys 0.52、yosys-abc、OpenSTA 2.0.17。[按固定修订准备 Liberty](../experiments/sta_probe/ihp/README.md#复现)，将目录记为 `$libs`。默认只用 SG13G2 典型角。重复给 `--corner` 可另选 `fast_1p32V_m40C`、`typ_1p20V_25C`、`slow_1p08V_125C`。映射总用典型角，分析时每角独立运行，校验模型内容和实际库名。

```sh
cargo build --release --locked
out=$(mktemp -d)
python3 -m xumi_tools.clockpaths examples/clocks/level.xum \
    --timing experiments/stage24/generated.xumt --relation experiments/stage24/generated.toml \
    --liberty "$libs" --out "$out/level"
python3 -m xumi_tools.clockpaths examples/clocks/level.xum \
    --timing experiments/stage24/generated.xumt --relation experiments/stage24/generated.toml \
    --liberty "$libs" --verify-report "$out/level/report.json"
python3 -m xumi_tools.clockpaths experiments/stage24/Pair.xum \
    --library local.links=experiments/stage24/Links.xum \
    --timing experiments/stage24/pair.xumt --relation experiments/stage24/pair.toml \
    --liberty "$libs" --out "$out/imported"
```

`--out` 用新建或空目录。除完整报告外还保留设计 IR、Timing IR、网表与来源映射、外接电路、SDC、逐角 Tcl、OpenSTA 回写的 SDC 与日志。模型由调用方提供，不随报告复制。`--verify-report` 重新编译、映射和执行 STA，要求输入、工具、结果及所有归档文件一致。JSON 和退出码共同表示检查结果。

| 退出码 | 状态 | 怎样使用 |
| ---: | --- | --- |
| 0 | `checked` | 约定路径逐项命中，明确豁免另计，检查中没有负裕量 |
| 1 | `violated` | 出现负裕量，保留所有结果。仍须检查 `unresolved`，相位未知时不能据此认定板上违例 |
| 2 | `error` | 输入、映射、工具、回写、覆盖或重放不符，不能沿用旧结论 |
| 3 | `unresolved` | 仍有首级跨钟路径缺少已知关系或审阅，保留数值供定位 |

任何状态都不签收全设计。`full_design` 和 `vivado` 均为 `not_run`。现有单钟入口对同一份 LevelBridge 双钟输入仍报 `E_CLOCK`。

## 时钟关系与检查范围

三种文件都以 `source`、`target` 指定两个不同的顶层时钟端口，需要完整的周期和波形。缺关系文件、重复建钟、其他时钟数、L0 例外或 I/O 预算不在这里处理。顶层未约束的 I/O 单列，不能用路径抽查代替接口验收。

- [未知](../experiments/stage24/unknown.toml)保留全部查询。工具按两份波形计算值，但不会由同频推断时钟有共同来源。
- [异步](../experiments/stage24/asynchronous.toml)只接受具名首级端点对的无重复列表和非空理由。每项逐字匹配 `实例.源信号 -> 实例.一级信号`。名字取自未知关系报告中的 `chains[].first`。不允许通配符、切第二级或按域整组切断。未明确审阅的首级继续检测并记为未决。此处登记了审阅者选择，工具无法证明理由成立。
- [派生](../experiments/stage24/generated.toml)限定零相位、50% 占空比、外接二分频。工具生成 `XumiClockBoard`，只有源主钟，外加分频器低有效复位 `xumi_div_reset_n`。核对实际 SG13G2 触发器与反相反馈、源时钟直达 CLK、Q 驱动目标钟，回读 `divider/CLK` 到 `divider/Q` 的生成关系。复位释放后首次源上升沿产生目标上升沿。目标端周期必须恰为源的两倍。这个外接电路是工程假设，不能据此认为用户电路内部已经包含分频器。

[实例与引脚检查](../extensions/ihp/sg13g2/engine/clockpaths/model.py)从展开后的 `sync_level` 和单比特通道同步链取得源、两级接收寄存器和域。沿实例绑定追到顶层时钟，按展平网表核对每个 Q、D、CLK 与两级 `ASYNC_REG`。时钟反相后，源代码中的下降沿在 OpenSTA 会显示为带撇号的时钟上升沿。只接受可定位、独立的接收状态和同相数据连接，未支持异步数据输入直达同步器、宽总线同步、其他器件和自由指定分频比。

[时序检查](../extensions/ihp/sg13g2/engine/clockpaths/sta.py)按每对实际端点分别查最差 min 和 max。以两个周期的最大公约数为相对边沿重复间隔，结合两端上升或下降的相位，独立检查最近的正建立窗口和非正保持窗口。报告以 ns 保留六位小数，按到达时间和要求时间复算裕量，容差 2 fs。回写另验源引脚、目标引脚、分频比和每条例外。未查其他寄存器路径、分频器反馈裕量、复位恢复移除、亚稳态概率、时钟树、寄生提取和厂商约束。

## 实测结果与反例

按预登记 `a23e0ac`，使用实现 `5ddd280` 和[独立检查](../experiments/stage24/test_clockpaths.py)复核。本地先用第 19 阶段冻结编译器运行两个原工程，再用第 20b 阶段候选二进制（SHA-256 前缀 `de6bf6ba02b0`）运行下表。Linux、Python 3.14.4、Yosys 0.52、OpenSTA 2.0.17、Icarus 12.0。[逐项记录](../experiments/stage24/paths.tsv)共 88 项，82 项回读数值，6 项明确豁免。未决行中的数值保留为工具观测。

| 输入与关系 | 有数值 / 豁免 | 观察 |
| --- | ---: | --- |
| LevelBridge，未知、目标钟在 3 ns 下降 | 4 / 0 | 一级建立窗口 +3 ns，保持窗口 −7 ns。相位未决 |
| 同一设计，[仅豁免一级](../experiments/stage24/level-async.toml) | 2 / 2 | 第二级的起止点、参考沿和裕量不变 |
| 同一设计，10 ns 生成 20 ns | 4 / 0 | 两级的建立窗口分别为 10 和 20 ns，保持窗口均为 0 |
| 同一设计，[0.1 ns 生成 0.2 ns](../experiments/stage24/tight.xumt)，三个角 | 12 / 0 | 快、典型、慢角分别有 1、2、2 项建立违例，最差为 −0.088108、−0.183274、−0.363849 ns |
| EventBridge，双主钟关系未知 | 16 / 0 | 请求、应答和两条就绪路径都保留，四条首级未决 |
| 同一桥，审阅后的异步 | 12 / 4 | 只豁免请求与应答的首级，两条就绪首级未决 |
| 同一桥，二分频 | 16 / 0 | 连同上两行，按逻辑端点逐项对照 [P0 原始记录](../experiments/constraints/relations/results.json)，参考沿和裕量一致 |
| [Pair](../experiments/stage24/Pair.xum) 导入 [Links](../experiments/stage24/Links.xum) | 16 / 0 | `local.links` 绑定到 `Crossings`，经 `Pair.crossing` 将 `clk_src/clk_dst` 接到 `ws/rd`。重新定位物理单元，四条链与直接编译的二分频桥逐项一致。缺键拒绝 |

[事件复核](../experiments/stage24/edges.sv)使用 LevelBridge 的实际映射文件、同一外接电路和 Liberty 功能模型。复位释放后核对八个源上升沿，派生钟在 15、35、55、75 ns 上升，25、45、65、85 ns 下降。每次下降后 1 ps 采样 `held_out/seen_out`，依次为 10、10、10、11。

另在临时副本上直接改变网表或 SDC。八次 OpenSTA 进程均返回 0，检查器均拒绝。

| 改动 | 首个可区分的观察 |
| --- | --- |
| 未知或已审阅异步场景再加整组切断 | 分别只剩 8 项，预期 16 或 12 项 |
| 用 Q 代替 CLK 作为例外发射脚 | 应豁免的四项仍在 |
| 异步例外扩到请求的第二级 | 只余 10 项，应为 12 项 |
| 用相同周期主钟覆盖派生钟，或把分频比改为四 | 仍有 16 项，但派生标识消失或周期变为 40 ns |
| 生成时钟源由分频器 CLK 改到同网顶层端口 | 数量和波形未变，回写对象与指定引脚不一致 |
| 将 LevelBridge 第一级 CLK 绕过反相器 | 四项都还在，实际捕获沿变为上升沿 |

完整复测还核对坏接线、丢失的同步标志、错倍率、空理由、越级例外、缺钟、错误库键和过期报告。下列第一条运行 14 项，需三份模型和 Icarus、vvp。省略 `XUMI_LIBERTY` 只查三项输入合同。第二条离线复查 P0 原有五项。

```sh
XUMI_COMPILER=target/release/xumi XUMI_LIBERTY="$libs" \
    python3 -m unittest discover -s experiments/stage24 -t . -v
python3 -m unittest discover -s experiments/constraints/relations -t .
```

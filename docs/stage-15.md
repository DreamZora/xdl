# 第 15 阶段　工程目标与时序

## 验收前登记

[F06、F11](language-feedback.md) 在工程工具层复核。沿用 [9a 的包图](stage-9a.md)、[9b 的引脚校验](stage-9b.md)、[10a 的映射与独立检查](stage-10.md)和 [P0～P2 的漏检判据](timing.md#现在能验证什么)。[源级与四路资源报告](stage-15-resources.md)另验。冻结默认编译器，保留现有语法和 L0 语义。

- 提供 `python3 -m xumi_tools.timing`，接受用户 Xumi、库、参数、约束和目标选择。用 Rust Timing IR 生成受限 SDC。支持单个上升沿主钟、完整顶层数据端口 min/max 预算和指定版本的 SG13G2 标准单元。遇到未覆盖的时钟、端口、例外、控制、精度、工具或模型即拒绝。
- Yosys 实际映射，按映射后结构独立枚举起止点。逐角运行 OpenSTA，对照实际库、时钟、端口、寄存器、边沿、延迟、路径和裕量。导出 SDC 单列未执行。违例保留负值，漏项和过期结果不得通过。没有 Vivado 验收、寄生、布线和板级结论。
- 复测 PipeAdd 十纳秒、收紧至一纳秒、单独收紧输出最小延迟。每角 41 对共 82 项，慢角建立和快角保持的违例复核 [P2 原始对照](stage-timing-modes.md)。第二组使用无复位掩码 RAM，深度与位宽各为二，检查 1R1W、四位存储和两位读旧值状态。独立核对同址掩码写仍读旧值。
- 预先列出反例。切换和回切实际 Liberty，交换同名文件内容，缺模型，漏预算，漏真实路径，错边沿，删除或改写报告、替换目标和输入后沿用旧结果。区分被拒绝、结果违例、工具错误和未执行。保留复现命令和实际覆盖。

## 使用自己的工程

[实现 647f15b](../extensions/ihp/sg13g2/engine/timing/__main__.py) 从仓库根运行。需要 Python 3.11+ 和默认 Rust Xumi。使用[第 14 阶段工程清单](stage-14.md)的源码、参数、时序、显式库、依赖和顶层 `[target]`。有包依赖或已有锁时检查对应的 `.lock`，按实际实例边核对可见性。时序入口记录声明文件，不执行清单中的测试。完整功能重放另用 `xumi_tools.project`。

```sh
cargo build --release --locked
out=$(mktemp -d)
python3 -m xumi_tools.timing examples/stage10/xumi.toml --export-only --out "$out/sdc"
python3 -m xumi_tools.timing examples/stage10/xumi.toml --liberty "$libs" \
    --check-sdc "$out/sdc/design.sdc" --out "$out/add"
python3 -m xumi_tools.timing examples/stage10/xumi.toml --liberty "$libs" \
    --verify-report "$out/add/report.json"
```

- 第一条工具命令只需 Xumi。读取 Rust 的 Timing IR、硬件 IR、RTLIL 和网表映射，重新调用 `--verify-map` 与 `--verify-rtlil`，按顶层实际端口逐位生成 `design.sdc`。结果为 `not_run`，退出码 0 只表示导出成功。`--check-sdc` 与本次生成的字节严格比较，不会执行外来的 Tcl。即使改动只涉及空白也要求重导。
- 后两条另需 PATH 中的 Yosys、`yosys-abc`、OpenSTA 2.0.17，以及按[固定 IHP 修订](../experiments/sta_probe/ihp/README.md#复现)下载到 `$libs` 的原始 Liberty。默认逐一分析三个角。可重复给 `--corner` 选择 `fast_1p32V_m40C`、`typ_1p20V_25C` 或 `slow_1p08V_125C`。映射始终使用典型角，所选角与映射角都验证文件内容。每角独立运行进程，检查实际加载的库名。
- `--out` 使用新建或空目录。完整分析通过返回 0 和 `met`，有负裕量返回 1 和 `violated`，两者都保存完整报告。输入、工具或覆盖错误返回 2，不发布成功报告。stdout 的 JSON 给出各角最差项和违例数，错误写入 stderr。`--verify-report` 在临时目录重新执行，核对完整报告及同目录的所有归档文件，已知违例复核一致时仍返回 1。换源码路径、工具二进制、清单、库、选角或约束都可能使原报告失效。
- `report.json` 包含输入和工具摘要、三类目标包解析结果、角、时钟、映射后单元计数和寄存器 Q 对应的源码别名。`views` 按角保留每个起点、终点和检查种类的到达时间与要求时间（fs）、有符号裕量（ns）。`design.netmap` 记录端口和实例来源。`raw.json`、`cells.json`、`mapped.v`、`map.ys` 以及每角的 Tcl 与日志可用于逐项核查。外部模型不随报告复制，临时使用的 `map.lib` 和 `view.lib` 分别是典型角和当前分析角。

也可以直接给 `.xum` 文件和 `--target` 选择器。此时只用所选清单的目标包，源码、参数、库和约束均来自当前命令。已有 `[target]` 的工程不能同时从命令行覆盖。可替换为用户的本地包图，当前适配器要求与[三角配置](../examples/stage10/sg13g2.toml)、[寄存器引脚](../examples/stage10/cells.toml)及[工具约定](../examples/stage10/opensta.toml)相符。输入转换时间与输出负载从包读取，包的脚本不执行。

```sh
python3 -m xumi_tools.timing experiments/stage15/User.xum --target examples/stage10/xumi.toml \
    --lib examples/stage10/PipeAdd.xum --timing experiments/stage15/user.xumt \
    --corner fast_1p32V_m40C --liberty "$libs" --out "$out/user"
python3 -m xumi_tools.timing experiments/stage15/Ram.xum --target examples/stage10/xumi.toml \
    -P W=2 -P D=2 --timing experiments/stage15/ram.xumt \
    --liberty "$libs" --out "$out/ram"
```

## 检查的边界

- 接受 L0 的默认场景、单主钟及绑定到它的上升沿子域，要求 `reset none`。所有数据端口都要有相对该钟上升沿的两端预算。时间按 ns 换算，拒绝低于 1 fs 的非整值，OpenSTA 六位小数回读要一致。非默认 10.125 ns 周期与 0.025、5.125 ns 波形已复测。多域关系、锁存、复位、同步器、例外、生成时钟和 DDR 均需另行验证。
- 单次综合使用 RTLIL，展平后按目标包核对实际时钟、控制脚和无别名的寄存器输出。只支持已建模的单输出组合单元与指定触发器。非空寄存器集合、每个捕获端有数据来源、每个数据输入与 Q 都能到达捕获端是本适配器的覆盖前提。常量输出、未使用数据位、未建模存储等不能据此确认时序。支持的 RAM 无镜像，综合前按 `$mem_v2` 复核单读单写、写时钟和未初始化位，读延迟取自 Xumi 映射，另统计映射后保留的具名字寄存器。别名丢失或合并不代表资源完全消失。
- [起止点集合](../extensions/ihp/sg13g2/engine/timing/mapping.py)从网表引脚方向和连线反向遍历得到，遇输入或 Q 即停止。每对只查最差 min、max，未穷举该对的每条内部路径或所有数据跳变。独立核对[对象与时序报告](../extensions/ihp/sg13g2/engine/timing/opensta.py)中的时钟波形、实际边沿、检查方向、端点和接口延迟，按到达时间与要求时间复算有符号裕量，容差 2 fs。警告、错误、缺项和令牌不符均拒绝。
- 理想钟、选定模型及外部负载下的结果限于此次映射与约束。未做寄生提取、物理签核、XDC 生效检查或 Vivado 运行。P0～P2 的其他专项保留[单独入口](timing.md#现在能验证什么)。

## 实测

[预登记 bcbb228](#验收前登记) 后，先用冻结版检查，再用本轮候选 XDL 0.6.0（可执行文件 SHA-256 前缀 `895c94287d46`）复测。Linux、Python 3.14.4、Yosys 0.52、OpenSTA 2.0.17、Icarus 12.0。下表每行均覆盖快、典型、慢三个角。

| 设计与输入 | 每角 min 和 max 合计 | 最差 min（ns） | 最差 max（ns） | 违例 |
| --- | ---: | ---: | ---: | --- |
| PipeAdd，10 ns | 82 | +0.127701 | +8.533904 | 0 |
| PipeAdd，只改为 1 ns | 82 | +0.127701 | −0.466097 | 慢角建立 16 项 |
| PipeAdd，只将输出 min 改为 −0.20 ns | 82 | −0.022299 | +8.533904 | 快角保持 5 项 |
| Ram，10 ns | 64 | +0.083806 | +9.019474 | 0 |

- 三组加法器共 738 项，按场景、角、逻辑起点、终点、检查种类与 [P2 记录](../experiments/constraints/modes/evidence/rtlil/views.tsv)逐项匹配，到达时间、要求时间和裕量完全一致。另用两文件 [User](../experiments/stage15/User.xum) 将主钟改名，核对 `User.u` 中的寄存器来源。快角切慢角，映射字节相同、裕量改变。拒绝用快角报告验慢角，切回后完整复核通过。
- [掩码 RAM](../experiments/stage15/Ram.xum) 为独立的无复位试例。两字各两位，1R1W 映射成四个字位触发器与两个结果触发器。按位预列写地址、许可、掩码、写数据、保留反馈、读取与输出的 32 对路径，三角 192 项全部命中。解释器 12 个事件通过，Icarus 加载同一映射文件与 Liberty 功能模型独立核对六个上升沿。同址更新先读到 1，下次读到 3，停读保持 2。该组没有覆盖越界、复位和初始化镜像。
- 直接在临时副本修改实际 SDC，再运行 OpenSTA。切掉 `left[0] → total[4]` 少两项，删除 `sum[4]` 的最小预算少一项，将该项从 −0.05 ns 改到 −0.06 ns 保持 82 项却读回错误延迟。三次进程都正常退出，三次都被检查器拒绝。另查漏钟、漏端口、错误边沿、带复位域、控制脚、同名错角、缺模型、改动约束后使用旧报告、截断日志、删改报告、库名或裕量标志遭修改。

从仓库根复测 [11 项测试](../experiments/stage15/test_timing.py)。省略 `XUMI_LIBERTY` 只跑四项基础检查，其余七项跳过。完整测试另需 Icarus 和 vvp。

```sh
XUMI_COMPILER=target/release/xumi XUMI_LIBERTY="$libs" \
    python3 -m unittest discover -s experiments/stage15 -t . -v
```

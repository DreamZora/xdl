# 第 34 阶段 · 工程工具与数字器件合并复查

**本轮采用工程清单中的镜像、按事件的多故障诊断和隔离的综合流程。** 数字器件验收覆盖两种配置，分开记录整机和位流证据。默认 Rust 编译器、核心语义和标准库维持第 28 阶段的 0.6.0 试用状态。本轮没有增加语言关键字，也没有发布新版本或冻结接口。

## 没有板卡时怎样验证

| 验证对象 | 实际运行 | 得到的证据和限制 |
| --- | --- | --- |
| [ECP5-85F 整机](stage-33a.md) | R8 handoff 固件、双时钟、复位打断、两次完整重启、GPIO 争用与卡低、看门狗、串口 | 每层 43,538 组引脚采样一致。16,625 个映射实例均有原库数字模型。实验封装用触发器分频。布线后逻辑连接经适配和进位模型副本修正，原始物理网表直接加载失败。未解码 ECP5 位流 |
| [iCE40 HX1K 外设子系统](stage-33b.md) | R8 外设、双时钟队列与串口。三份配置独立综合布线、打包、从位流解码。驱动与预期独立于管脚约束 | 正常配置 RTL、映射、布线单元和位流解码各 5,522 组八路采样相同。错脚与分频错误首差在第 17、252 拍。位流仿真无需原语库。布线单元另有零时刻模型修正。未装载整机或固件 |

优先从归档的 iCE40 二进制配置复跑。只需 Python、IceStorm 和 Icarus。工具版本和解包环境见 [33b](stage-33b.md#重放与独立重建)。每次使用新的输出目录。最后两条单测核查归档、引脚判据和反例，不重新布线。

```sh
python3 -m experiments.stage33b --replay --out target/hx-replay
python3 -m unittest discover -s experiments/stage33a -t .
python3 -m unittest discover -s experiments/stage33b -t .
```

完整重建分别使用 [ECP5 工具环境](stage-33a.md#复测)和 [HX1K 工具环境](stage-33b.md#重放与独立重建)。两次运行之间应切换到对应目标的工具和数据库。使用相同程序、路径和工具时可用 `cmp` 核查报告。换工具时需要逐项核对来源、实测参数、原库失败和引脚序列。

```sh
python3 -m experiments.stage33a --compiler target/release/xumi --work target/ecp5-fresh
cmp target/ecp5-fresh/results.json experiments/stage33a/results.json
python3 -m experiments.stage33b --compiler target/release/xumi --out target/hx-fresh
cmp target/hx-fresh/results.json experiments/stage33b/results.json
```

零延迟数字仿真只覆盖当前设计实际用到的单元、模式和测试输入。没有验证全部硅片资源、上电配置过程、引脚电气、亚稳态和板级可靠性。布局布线的同域时序估计另列。实板步骤已由上述数字验证替代。10b 的 Vivado 设计对象和时序约束仍缺工具环境。独立真人评审暂不考虑，未记作通过。

## 工程与硬件取舍

| 阶段 | 复测结果 | 处理 |
| --- | --- | --- |
| [29 复用](stage-29.md) | 1,200 次构建。修改未用成员的配对中位数节省 3.908 ms，完整编辑多用 3.181 ms | 整轮仅 8/20 次较快，低于 15/20。保留显式试验入口 |
| [30a FIR](stage-30a.md) | Verilog 多 11 个通用单元可拆为乘法支路 +15 和量化路径 −4。静态移位在两路增加一级深度，并改变未知位掩码 | 保留原实现和四态反例 |
| [30b 选择器](stage-30b.md)与[30c 时序](stage-30c.md) | 240 项二态等价通过，36 个时序视图检查 110,340 项。65 位字级典型角原版 −7.505625 ns，树形 −0.852367 ns | 2 ns 约束仍违例，四份映射面积均增加。树形保留在工程试验 |
| [30d 综合](../experiments/stage30d/README.md) | 观察用的 JSON 导出改变了映射。修复后公共时序入口与独立流程的 4,814 项一致。旧双域表的 88 项按端点复核 | 导出与综合分进程执行，旧报告不能直接混比 |
| [31 采集工程](stage-31.md) | 两包共用一个库，6 组共 7,938 个事件。含故障和未隔离对照共 56 次硬件回放 | 保存写前快照，按字节隔离无效内容 |
| [31b 镜像](stage-31b.md) | [R8 四套工程](stage-31-r8.md)在带锁迁移前后各通过 63,362 个事件。[编辑器](stage-31-editor.md)可定位未保存的内容错误 | 声明、缓存、实际读集和包权限分别检查。SG13 带初值 RAM 的映射仍拒绝 |
| [32 多故障](stage-32.md) | 三个工程、三对错误、八组输入共 9,730 个事件。16 次单修均有残差，合修均通过，撤销均复现 | 交付按位和按事件查询。未证明具体 RAM 写入来源或独立修改速度 |

合并时补修了三个问题。事件查询未传递镜像，导致合法 ROM 被拒绝。资源和时序工具把未用镜像也计入网表读集。符号链接能通过输入检查，却在复制后丢失。现有回归同时核对原版、草稿、旧锁、旧报告和故障包。见 [F28、F29 及原项补充](feedback-results.md#追加反馈)。

## 合并复测

基线 `0c6e7f3`。本轮未修改 Rust 构建输入。使用第 28 阶段的默认程序，SHA-256 为 `5315edc05682046c7e0fa53432965024610356db9756113dd5bdf9e88c9e3bdb`。重新运行[原核对程序](../experiments/stage28/README.md)读取保留的五份程序和十四份报告，得到相同的历史摘要。这一步没有重新生成所有旧负载或重编可选引擎。

在两个干净代码状态分别复查。先在 `b6a00a4` 跑全部实验测试、采集工程、R8 镜像与多故障重放。再在 `1a94c5c` 使用[合并入口](../experiments/stage34/__main__.py)运行六组。两次均为 **427 个模块，1,796 项通过，零跳过**。见[分组记录](../experiments/stage34/results.json)。测试包含归档核对，器件重建、独立综合、完整工程运行另列。耗时样本沿用第 29 阶段登记的机器和修订。

从有完整历史的仓库根运行。全量检查使用 Linux x86-64、Python 3.14.4、Git、OpenSSL、LLVM 21、Yosys 0.52、Icarus 12.0、OpenSTA 2.0.17 和 [SG13G2 模型](stage-15.md)。设置 `XUMI_LIBERTY` 指向模型目录。合并入口把每组的模块名、日志、计数与编译器摘要写入新的 `target/stage34/run-*` 目录。漏装工具导致的跳过、空组、测试失败或编译器被换掉都不能通过。

```sh
set -eu
cargo build --release --locked --bin xumi
exe=target/release/xumi
python3 -m experiments.stage34 --compiler "$exe" --jobs 6
work=$(mktemp -d target/merge34.XXXXXXXX)
python3 -m experiments.stage30a --compiler "$exe" --jobs 3 --json "$work/fir.json"
cmp "$work/fir.json" experiments/stage30a/results.json
python3 -m experiments.stage30b --compiler "$exe" --jobs 3 --json "$work/pick.json"
cmp "$work/pick.json" experiments/stage30b/results.json
python3 -m experiments.stage30c --compiler "$exe" --liberty "$XUMI_LIBERTY" --jobs 3 --compare
python3 -m experiments.stage31 --compiler "$exe" --compare experiments/stage31/results.json --save "$work/hub.json"
python3 -m experiments.stage31r8 --compiler "$exe" --compare --save "$work/r8.json"
python3 -m experiments.stage32 --compiler "$exe" --verify
```

同一环境下，30a、30b 复测报告逐字节相同，30c 保留负裕量的对照通过。31、31b、32 的新结果与各自归档匹配。不同的编译器构建可能有不同摘要，需先查版本与输入。后续取舍见[路线图](roadmap.md#本轮结论与后续优先级)。

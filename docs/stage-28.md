# 第 28 阶段 · 逻辑库与复杂工程的本地候选

**交付 0.6.0 本地试用包，暂不发布稳定版。** 本轮从 `fe1fd44` 开始，[执行顺序](roadmap.md#第-20-至-28-阶段执行顺序)在 `70ef6a1` 登记。默认 Rust 二进制能按名字导入 Xumi 库。工程清单、外部工具和库获取由可选工具处理。没有更改硬件时钟、状态或存储碰撞规则。

## 如何试用

从仓库根运行。使用静态包时在解包目录将 `target/release/xumi` 换为 `./xumi`，略过第一行。解包应使用空目录。

```sh
cargo build --locked --release
target/release/xumi examples/std/MaskedPick.xum --library std.bits=stdlib/std/bits.xum --emit sources
target/release/xumi examples/std/MaskedPick.xum --library std.bits=stdlib/std/bits.xum --sim examples/std/MaskedPick.jsonl
```

检查 `bindings` 中的逻辑键 `std.bits`、声明名 `Bits`、局部名 `B` 和实际文件。仿真检查四个样本，取消映射应报 `E_IMPORT`。也可从[自定义库](source-libraries.md#从零创建库)、[多包工作区](logical-project.md)和[试用组件](../experiments/stdlib/std/README.md)开始。

## 分支结论

| 范围 | 可用结果 | 限制与选择 |
| --- | --- | --- |
| [20a](stage-20a.md)、[20b](logical-libraries.md) | 六工程 17,151 个样本。五工程四格式综合前后 40 次回放。保留路径、原有 `--lib`、显式键和局部别名 | 两种写法混用时，发现顺序一度使 6 个排列中的 3 个漏读成员。[回归](../tests/logical_libraries.rs)与 `4dfb661` 修复后每种均读全十文件，各一次 |
| [20c、20d](logical-project.md)、[20e](stage-20e.md) | 按包核验来源、依赖锁和离线恢复。20 轮共 260 对冷暖构建。编辑器支持未保存依赖。Git 支持固定 SHA-1、SHA-256 提交 | 共享私有实现及未实例化成员改动可令三个单元全重建。HTTPS 仅测本机回环。未测公共托管服务和并发写入 |
| [21](stage-21.md)、[22](stage-22.md) | 四组同形错接全部由独立端点表检出。十个普通 Xumi 模块分六组。含反例共 184 次硬件回放 | 未采纳自动配线语法。保留原局部类型试验。双槽断开反压路径的代价是满槽释放沿不能同时接收 |
| [23 仿真](stage-23.md)和[时序](stage-23-timing.md) | 99 套完整 8,059 拍，100 套拒绝。88 套同负载峰值中位数下降 18%。时序 1,007 套可绑定，1,008 套冷拒绝中位数从 79.02 降至 29.05 ms | 总仿真耗时与合法输入时序绑定未证实整体提速。引用各阶段隔离配对测量，合并时复查边界与响应，未把并行回归用作测速 |
| [24 多时钟](stage-24.md)和[25 验证](stage-25.md) | OpenSTA 82 项有数值，6 项显式豁免，含故意收紧后的 5 项建立违例。Yosys SAT 32 组，32 个反例和 32 个前提见证全部回到解释器 | 时序关系未知的路径仍未决。Adder 覆盖全部 17 个二态输入位的组合，时序例只检查第 2 到第 8 步 |
| [26 处理器](stage-26-cpu.md) | 原布局、逻辑库、三层包各 63,362 个事件。脏行中途重启保留 0 到 4 字。硬件检查 56 次 | 写指令退休不承诺缓存已写回。修复 [F27](language-feedback.md#f27-综合流程的可比性) 后四路同流程综合计数各自相等 |
| [26 加速器](stage-26-npu.md) | 上游 nv_small 保留控制与写回。十处 Xumi 回接，点积验证 367,500 个向量。默认模型与无延迟调度组合使 58,328 次读取提前采入新行 | 完整模型与上游回接见独立阶段记录。合并核验只重跑移库、实例和四路输出。无冲突工作负载的结论不适用于同址读写 |
| [26 数据通路](stage-26-dsp.md) | FIR、Sobel 合计 1,303 拍，保留 12 个故障首差，144 次综合前后回放 | 视频单元数持平。FIR 的 Verilog-2001 多 11 个，其余少 4～6 个。尚未取得器件面积与时序证据 |
| [27 编辑](stage-27.md) | 相同四道双故障题的首差覆盖 5/8，整段回放将 8/8 处改动纳入对差异有效的候选。八次单改均有残错，四次合改均通过 | 现有题复核只验证查询和修补。无新增盲测或人工提速证据 |

## 可复现的静态包

源修订 `4dfb6616c476b1869b6c4942cb2c23fdefc7e960f2f6c361b0ceae00cae05e7d`。两次从该 Git 修订隔离构建，在同机同工具链上压缩包逐字节相同。后续报告和归档提交不影响该修订的编译器输入。打包命令把实际修订写进清单，在其他提交执行时摘要会改变。

| 项 | SHA-256 |
| --- | --- |
| 压缩包 | `aefd7e86bd5acc1b9c76ae0d7aba424064705d2be63266961f4b70dde0c88318` |
| 包内静态程序 | `351e0618cc52d5cc9c767d72a236fd6907264c495179ca5715f19424c59ac1ac` |

[打包程序](../experiments/stage18/__main__.py)在空环境执行正反例。只验 Linux x86-64。包含默认解释器、示例、源码库、说明与清单。可选 Python 工具、LLVM ORC、局部类型构建、外部综合和时序工具不在包内。普通 release 与静态包的构建参数不同，分别核验摘要。

```sh
set -eu
work=$(mktemp -d)
git clone --quiet --no-hardlinks . "$work/xdl"
git -C "$work/xdl" checkout --quiet --detach 4dfb661
(cd "$work/xdl" && python3 -m experiments.stage18 --out "$work/xdl.tar.gz")
sha256sum "$work/xdl.tar.gz"
```

## 合并复测

**十四份报告均匹配。** [最终摘要](../experiments/stage28/results.json)使用修复混合导入后的四份候选程序和第 19 阶段的对照程序。R8 完整硬件重新回放，均从独立进程启动综合。另用最终程序核验 [16 次综合对照与逐步统计](../experiments/stage26cpu/synth-order.json)。更新最终摘要后单独重跑第 28 阶段四项离线回归，含删去硬件结果、改一个单元、重复 JSON 键与错误的引擎摘要。

从仓库根按[复测入口](../experiments/stage28/README.md)准备五份程序和十四份报告。原六份沿用第 19 阶段的字节检查，另八份检查规范化后的 JSON。只在归档明确列出的字段替换实测的编译器摘要。包内程序另做独立试用，不与普通 release 混用摘要。固定 Linux x86-64、Rust 1.93.1、Python 3.14.4、LLVM 21.1.8、Icarus 12.0、Yosys 0.52、OpenSTA 2.0.17。

- 普通 release SHA-256 为 `5315edc05682046c7e0fa53432965024610356db9756113dd5bdf9e88c9e3bdb`。单独和四配置并行构建的默认程序相同。构建输入为 `4dfb661` 的 Rust 源码、构建脚本和 Cargo 文件。
- `cargo fmt --all -- --check` 通过。在默认、局部类型、ORC 和两者组合四种配置下，`cargo test --locked --all-targets` 分别执行 349、352、368、371 项，共有的用例不累加。各自通过 `cargo clippy --locked --all-targets -- -D warnings`。每组默认忽略的十项另用默认 release 串行执行，含存储、时序、仿真容量及层次修改。
- 干净克隆 `69d097b`，只复制本轮普通 release 程序，设置三角模型目录与工具路径。按 Git 跟踪的 `experiments/**/test*.py` 生成 413 个测试模块，分六组用 `python3 -m unittest -v` 执行。1,708 项通过，无跳过。未用本目录的缓存替代缺失的已跟踪文件。
- [第五阶段](stage-5.md)重新执行 52 项。额外检查两种 RTL 的共同电路和嵌套位宽。[多时钟短测](stage-8c.md)覆盖 15,322 个正常事件、17 个拒绝和 4 个首差。十次历史故障包重放中包含四项预期的跨版本拒绝。
- 合并版还单独复查了 R8 三种命名与预写开关的组合、逐步优化统计、时序边界的 43,364 项绑定、两个工作区冷暖循环及 27 的双故障修补。N5 复核了十一组回放归档。各阶段较长的隔离测速和上游重建均保留原二进制标识。
- 包内的静态程序另验六种混合导入顺序、带锁工作区、R8 快速对照、64 条验证见证重放与双故障编辑。宿主使用仓库中的 Python 测试工具。快速对照不含硬件综合，见证重放不重新调用 SAT。

## 外部条件

- 当时未做 R8 实板测试。新计划改为[第 33 阶段器件仿真](roadmap.md#第-29-至-34-阶段执行顺序)，核对串口、GPIO 与重启。
- 10b 缺 Vivado。需实际打开目标设计，确认时钟、约束对象、优先级和真实路径覆盖。现有 [OpenSTA](stage-24.md) 与 [Tcl 参数检查](stage-10.md)只覆盖各自范围。
- [第四轮评审](stage-round4.md)的真人组未测。第 29 阶段起暂不考虑，不影响后续工作的执行。

既有 [vvp 崩溃](vvp-fault.md)仍缺首次异常写入的现场，继续保留[四态替代路径](vvp-allocator.md)和故障采集步骤。后续工程问题按[反馈表](feedback-results.md)继续登记。

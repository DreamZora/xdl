# XDL

XDL 是面向人和 AI 迭代的独立参数化硬件描述语言。首轮选择 **`next` 具名方程**，把“下一拍变成什么”和“输出连接到哪里”写成两类明确的定义。

**[XDL 1.0.1](https://github.com/DreamZora/xdl/releases/tag/v1.0.1)** 提供 Linux x86-64 静态程序、标准库、用户库与扩展示例。仅向现有私有仓库成员发行，见[使用范围](RIGHTS.md)。按[下载与验收](docs/1.0.1.md)核对附件，然后从包内 START.md 开始。也可[从源码构建](#rust-快速开始)。

**升级前请检查 [XExtend 和 XNarrow 的默认位宽及旧锁](docs/patch-migration.md)。** 1.0.1 发行包中的标准库含三个组件。试用组件移至 [experiments/stdlib](experiments/stdlib/README.md)，需显式选用。[性能报告](docs/f62-final.md)逐项列出等待时间。硬 RAM 采用 [HX1K 双块与双域](docs/verified-ram.md)和 [HX8K 固件启动](docs/verified-system.md)的原始可执行模型。另见[支持范围](experiments/patchkit/SUPPORT.md)、[复验命令](experiments/patch_release/README.md)、[路线图](docs/roadmap.md)及[旧版 1.0.0](docs/1.0.md)。

**开发版的[标准库组件已统一为小写](stdlib/README.md#组件改名与迁移)。** 例如 `import std.numeric` 后使用 `numeric.narrow[W = 26, N = 8]`。库键不变，原组件名和实现文件名需要更新，已使用锁的工程需重新核对来源并制锁。运行[标准库组合示例](examples/std/Blend.xdl)时传入 `--library-root stdlib`。超出声明覆盖只提示，结构约束照常检查，见[参数规则](docs/stage-91-parameters.md)。另可用[同宽错接检查](docs/stage-92-wiring.md)核对信号来源。

**[第 93～103 阶段](docs/roadmap.md#第-93-至-103-阶段)已完成候选复核。** [Linux 本地候选](docs/stage-103.md)使用 5 个库键、13 个公开组件。可直接[选择缓冲和队列](stdlib/README.md#选择流控组件)、[按运行时下标读位段](stdlib/README.md#从一字中读出动态位段)或[用局部记录保护补码端口](docs/stage-95-packed.md)。含块 RAM 的器件工程优先输出 `rtlil`、`sv` 或 `v`，[通用门级输出会展开 RAM](docs/stage-101-devices.md)。[四语言同题对照](docs/stage-94.md)和[独立修改](docs/stage-103-transfer.md)分别记录功能、成本和首次失败。

RC2 减少了[映射生成与核验](docs/stage-83map.md)的重复工作，保留源码位置和重复键检测。另修复[掩码替换与输出占用库目录](docs/stage-78.md)，支持[单工程编辑器](docs/stage-81editor.md)读取显式库根。导入旧版库总索引的工程也须复查依赖锁。

同修订的[外置编辑器](docs/stage-90a.md)可按每个依赖包声明的目录解析普通源码库。连续编辑可[显式复用检查进程](docs/stage-90b.md)，依赖遍历已[减少临时对象滞留](docs/stage-90d.md)。多包工程示例见[带私有 ROM 的采样工程](docs/stage-86projects.md)和[从错误回到波形与源码](docs/stage-90c.md)。[开发版验收](docs/roadmap.md#开发版验收)单列编辑、仿真和网表验证，RC2 安装包保持原样。

从当前源码运行 `cargo build --release --locked` 即可构建当前版本。用 `target/release/xdl --session-v1` 连续编辑或重放，用 `--emit netmap` 与 `--verify-map` 导出及核对四格式映射。两条路径共用一个程序，无需套用试验补丁。详见[操作示例与验收范围](docs/development-validation.md)。

可直接复制[独立帧校验工程](examples/stage81/README.md)体验离线构建、普通用户库换根和自定义器件包。位宽转换的[兼容范围](docs/stage-80.md)仅限四个参数点。另有[双时钟采集和带停顿的配置表](docs/stage-82.md)可对照首次实现、修改和硬件成本。

[正式工具链架构](docs/architecture.md)已确定采用 Rust、独立硬件 IR、直接输出与双引擎仿真，CIRCT 可选。Rust 版支持[多时钟层次、事件桥、异步 FIFO](docs/stage-8c.md)与增量编译、[父子直接异步复位](docs/stage-n1b1.md)、主钟和顶层单沿 I/O 预算检查、解释仿真、IR 查看、双格式 RTL 和[两级 RTLIL 直出](docs/stage-8a.md)。多时钟重放使用显式事件。Rust 支持[带镜像的 ROM、可选初值的 RAM 和同步 FIFO](docs/storage.md#rust-存储与镜像)。[进程内 LLVM ORC](docs/stage-7d3.md)可选，默认解释器无需外部 LLVM。早期[外置实验](experiments/orc/README.md)仍可单独读取硬件图。

**[第 67～68 阶段](docs/roadmap.md#第-67-至-68-阶段)** [接收端丢记录](docs/stage-67.md)时可选择保留提交位、先排空或明确放弃。两种存储映射的[实际写入检查](docs/stage-68.md)能发现外部输出完全相同的重复写。HX1K 的偏斜预算已单独核验，保持与板级时序未签核。

**[第 65～66 阶段](docs/roadmap.md#第-65-至-66-阶段)** [双域热重启](docs/stage-65.md)在保留队列和链路状态时允许任一侧清零本地业务。显式扩展 [`ice40.ram` 1.1.0](docs/stage-66.md) 支持逐脚核对 RAM 时序，更新包后需重新制锁。三份 HX1K 位流的已知输出符合预期，保持、偏斜和板级时序仍缺证据。

**[第 63～64 阶段](docs/roadmap.md#第-63-至-64-阶段)** 同步复位预算可以写成 `reset tx_rst relative rising(tx_clk) min 100ps max 0.2ns`，见[完整示例](docs/stage-63.md)。[双时钟缓冲工程](docs/stage-64.md)对照停钟、反压、复位时的取消和两种 RAM 映射。当前翻转位握手要求联合复位，单独复位一侧可能导致虚假交付。

**[第 60～62 阶段](docs/roadmap.md#第-60-至-62-阶段)** 新增[映射后数字回放](docs/stage-60.md)和[双时钟工程的三角静态时序检查](docs/stage-61.md)。[参数化状态对照](docs/stage-62.md)说明何时选择移位、静态生成或当时的 `std.queues.XDelay`（现为 `std.queues.delay`），列出了逻辑成本和修改后重建时间。

**[第 57～59 阶段](docs/roadmap.md#第-57-至-59-阶段)** 现可从显式目录加载 [SG13G2 时序任务](docs/stage-57.md)，用同一个 `xdl` 绑定[多路同步流水线](docs/stage-58.md)。[UP5K 多级乘积](docs/stage-59.md)有独立的外部寄存器映射任务。两份固定版本的综合工具在默认 DSP 推断下会把一种移位寄存器写法错误地优化成零，详见[复现与首差](docs/stage-59packed.md)。

**[第 56 阶段](docs/stage-56.md)** 优化了 Linux 下扩展包的路径核对。八级目录中重复请求同一份 SystemVerilog 的耗时从约 342 µs 降至 240 µs，仍会重新检查包内容和访问权限。

**[第 55 阶段](docs/stage-55.md)** 可直接把工程包或厂商包目录传给同一个 `xdl`，编译和解释都无需先运行工程工具。下面先用本地逻辑包仿真，再加一个目录生成 iCE40 的 SystemVerilog。选择器件时，仿真仍执行 XDL 行为。外部模型、引脚和综合网表见[独立回放](docs/stage-55eda.md)。

```sh
cargo build --locked --release --bin xdl
set -- examples/stage54bind/Bank.xdl --extension examples/stage54bind/local
target/release/xdl "$@" --sim examples/stage54bind/short.jsonl
target/release/xdl "$@" --extension extensions/ice40/register --device ice40 --emit sv
```

**[第 54 阶段](docs/stage-54.md)** 同一个 `xdl` 负责普通 XDL 的编译与解释。用 [`--library-root DIR`](docs/stage-54roots.md) 指定源码库根，多个根命中不同索引会报错。工程工具用 [`--extension DIR`](docs/stage-54project.md) 选择自研或厂商包，按需[替换物理单元](docs/stage-54bind.md)或[运行包内工具](docs/stage-54contract.md#从工程或外部构建系统使用)。库与包都不会因放在源码旁边而自动启用。

**[第 53 阶段](docs/stage-53.md)** 支持用[未修改的 iCE40 引脚模型](docs/stage-53io.md)从首拍回放。UP5K 的 8×8 全积在 50 MHz 保留一拍，可选[近邻 DSP 布局](docs/stage-53dsp.md)或[固定位置的纯逻辑实现](docs/stage-53place.md)。[独立时序复核](docs/stage-53db.md)覆盖组合 DSP 路径，内部带寄存器的模式只报告可见边界。

**[第 52 阶段](docs/stage-52.md)** 默认支持[记录、枚举、组合函数、静态生成、索引和方向接口](docs/syntax.md#rust-具名数据与参数化结构)。[计数树](experiments/stdlib/native/README.md)提供可选的原生实现。块 RAM 采用 [HX1K 数字验证](docs/stage-52ram.md)，另列[冷启动差异](docs/stage-52cold.md)。[UP5K 三拍逻辑乘法](docs/stage-52pipe.md)满足 50 MHz。

**[第 41 至 51 阶段](docs/stage-51.md)** 修复了注释吞掉驱动、合法嵌套条件被拒绝和库导入顺序改变绑定结果等问题。默认支持[局部类型、定宽移位、位串重复与全积](docs/syntax.md)。[实验库](experiments/stdlib/std/README.md)含 14 组 45 个公开组件。配套工具支持[静态生成](docs/stage-47a.md)、[记录与接线](docs/stage-47b.md)、[枚举译码](docs/stage-47c.md)、[事务检查](docs/stage-47d.md)和[跨文件编辑](docs/stage-47e.md)。

**[第 39、40 阶段](docs/stage-40.md)** 新增可选的[字级 RTLIL 同步读转发](docs/stage-39a.md)。同址读新值时可恢复硬 RAM 映射，代价是更多寄存器和沿后逻辑，默认关闭。另有[两拍选择器的 2 ns 时序核验](docs/stage-40a.md)与[可直接生成的带锁分派工程](docs/stage-40b.md#生成绑定后的工程)。见[当时的安排](docs/roadmap.md#第-40-阶段之后)。

**[第 35 至 38 阶段](docs/stage-38.md)** 对照了[单拍选择](docs/stage-35a.md)与[显式流水](docs/stage-35b.md)，并核对 [HX1K 位流](docs/stage-36a.md)和 [ECP5 调色板](docs/stage-36b.md)的初值。带掩码的 `read_new` 可用[独立构建](docs/stage-36d.md#复跑)试验硬 RAM 映射。小规模存储会增加触发器，默认关闭。

**[第 29 至 34 阶段](docs/stage-34.md)** 支持[在工程中锁定 ROM 和 RAM 镜像](docs/stage-31b.md)和[按时钟事件排查多处故障](docs/stage-32.md)。[双时钟采集工程](docs/stage-31.md)覆盖跨包、反压和同址更新。器件验证不需要开发板。[ECP5](docs/stage-33a.md)运行 R8 整机，[iCE40](docs/stage-33b.md)用归档位流重放外设和两种故障。两者都只验证已用配置的数字行为。

**[第 20 至 28 阶段本地候选](docs/stage-28.md)** 已接入逻辑导入、[工作区与依赖锁](docs/logical-project.md)、[离线 Git 源码](docs/stage-20e.md)、[双域时序检查](docs/stage-24.md)、[形式反例回放](docs/stage-25.md)和[编辑诊断](docs/stage-27.md)。默认解释器在[同一预算下运行了 99 套整机](docs/stage-23.md)。[处理器](docs/stage-26-cpu.md)、[加速器](docs/stage-26-npu.md)与[信号和视频](docs/stage-26-dsp.md)各自记录了工程验证的范围。仍为 0.6.0 本地试用版。

**第 12 至 18 阶段本地验收**覆盖了[24 条工程反馈](docs/feedback-results.md)、[七个试用库模块](experiments/stdlib/README.md)、[五个迁移工程](docs/stage-17.md)和[第二轮性能测试](docs/stage-16.md)。默认 Rust 二进制不依赖 Python 或 LLVM。[局部类型](docs/stage-12c.md)当时单独试验，经[第 43 阶段复核](docs/stage-43.md)后进入默认构建。[本地打包及限制](docs/stage-18.md)列出已测平台、旧故障包兼容范围与未完成的外部验收。

**[用名字导入自己的库](docs/logical-libraries.md)**。用 `export` 和 `private` 声明成员。调用方写 `import common.math`，用 `math.sum` 实例化。库的位置由命令行或[工程清单](docs/logical-project.md)指定。用户库和[标准库](stdlib/README.md)共用这套规则，也支持[相对路径](docs/source-libraries.md)。[示例与运行方法](docs/import-usage.md)覆盖组合逻辑、状态和同名模块。

```sh
cargo build --locked --release
target/release/xdl examples/native/BlockFold.xdl --sim examples/native/short.jsonl
target/release/xdl examples/word_view/ProductView.xdl --library-root experiments/stdlib --sim examples/word_view/short.jsonl
target/release/xdl examples/std/Blend.xdl --library-root stdlib --sim examples/std/blend.jsonl
target/release/xdl examples/imports/AudioMeter.xdl --emit sources
target/release/xdl examples/imports/AudioMeter.xdl --sim examples/imports/AudioMeter.jsonl
```

[第 19 阶段](docs/roadmap.md#第-19-阶段)另记录 [RAM 首读与未写位](docs/ram-defined.md)、[通用饱和的综合成本](docs/narrow-fix.md)及 [vvp 历史故障定位与四态回放](docs/vvp-fault.md)。

可选工程工具从仓库根运行，使用 Python 3.11+。先完成下方 Rust 构建。

```sh
python3 -m xdl_tools --help
python3 -m xdl_tools extensions --extension examples/stage54bind/local --extension extensions/ice40/register
python3 -m xdl_tools catalog list --std
python3 -m xdl_tools catalog show --std std.numeric.extend -P W=16 -P E=3
python3 -m xdl_tools project experiments/logical_project/workspace/xdl.toml --locked --compiler target/release/xdl
python3 -m xdl_tools editor fmt examples/blink/next.xdl
```

[编辑器会话](docs/stage-90b.md)支持在可信 POSIX 工作区显式指定 `--compiler-session persistent`，连续编辑时复用同一编译器。

[接线与布局](docs/stage-12d.md)、[首差追踪](docs/stage-12b.md)、[有界范围](docs/stage-12c-ranges.md)、[静态生成](docs/stage-12e.md)、[外部进程](docs/stage-16-process.md)、[资源](docs/stage-15-resources.md)和[时序](docs/stage-15.md)各自列出复测命令与依赖。[采样检查](docs/stage-12f.md)通过 Python 库调用。

[路线图与验收边界](docs/roadmap.md)汇总各阶段进度。可以从三份工程入手。

| 工程 | 已验证的内容 |
| --- | --- |
| [双时钟 RISC-V MCU](docs/stage-r8.md) | 启动、看门狗恢复、缓存、DMA、中断和 UART。[ECP5 布线](docs/stage-r8-board.md)已复核，收发、复位和 GPIO 改用[器件数字仿真](docs/roadmap.md#第-29-至-34-阶段执行顺序) |
| [卷积加速器 SoC](docs/stage-n4b.md) | 裸机固件连续执行两个任务，覆盖轮询、中断、错误重试与全量扫描。[规模测试](docs/stage-n4b-scale.md)区分原生整机与分拆回放 |
| [NVDLA 直接卷积](docs/stage-n5.md) | 十处 XDL 实现接回原始 nv_small 工程，核对一个真实负载的地址、部分和、输出与完成。其余逻辑继续使用上游实现 |

本仓库使用 Git SHA-256。早期记录中的 SHA-1 提交可按前缀查[迁移对照表](docs/commit-map.tsv)。表中 382 个提交依历史顺序排列，文档和复测命令已采用新编号。

## Rust 快速开始

用 Rust 和 Cargo 在仓库根目录构建，实测工具链为 1.93.1。编译完成后可单独运行 `xdl`。

```sh
cargo build --release --locked
target/release/xdl examples/blink/next.xdl -P CLK_HZ=18 -P BLINK_HZ=3 --sim examples/blink/short.jsonl
target/release/xdl examples/blink/next.xdl -P CLK_HZ=18 -P BLINK_HZ=3
target/release/xdl examples/adder/next.xdl -P W=65 --emit v -o target/adder.v
target/release/xdl examples/adder/next.xdl -P W=65 --emit map -o target/adder.map.json
target/release/xdl examples/adder/next.xdl -P W=65 --verify-map target/adder.map.json --verify-v target/adder.v
target/release/xdl examples/clocks/level.xdl --events examples/clocks/level.jsonl
target/release/xdl examples/clocks/level.xdl --emit ir
target/release/xdl examples/storage/rom.xdl --image CODE=examples/storage/rom.hex --events examples/storage/rom.jsonl --known-bits
target/release/xdl examples/timing/Blink.xdl --timing examples/timing/board50.xdlt --emit timing
```

第一条 `xdl` 命令直接执行[五拍 Blink 短测](docs/stage-6a.md)，第 4 拍 LED 亮，第 5 拍复位熄灭。用 `--sim -` 可从标准输入逐行传入 JSON，无需外部仿真工具。

在 Linux x86-64 上安装 LLVM 21 共享库和对应的 `llvm-config` 后，可以试用进程内 JIT。用独立构建目录保留默认版。

```sh
cargo build --release --locked --features llvm-orc --bin xdl --target-dir target/orc
target/orc/release/xdl examples/blink/next.xdl -P CLK_HZ=18 -P BLINK_HZ=3 --sim examples/blink/short.jsonl --engine orc
```

常驻请求可加 `"engine":"orc"` 复用已编译代码。支持组合逻辑或一个同步复位时钟域，含中间值在内最多 128 位。显式事件请用解释器。[十组分长度实测](docs/stage-7d4.md)后保留默认解释器。连续复用同一批输入的 Rust 程序可单独评估 ORC。

交互调试默认每行立即返回。重放完整轨迹时，可在 `--sim` 或 `--events` 后加 `--batch-size 256` 合并输出。仍逐条检查，遇到错误先写出之前通过的结果，再报告首错。采用逐问逐答的调用方请保留默认值 1。

```sh
target/release/xdl examples/blink/next.xdl -P CLK_HZ=18 -P BLINK_HZ=3 \
  --sim examples/blink/short.jsonl --batch-size 4
```

编辑器和 AI 可以保持 [`--session-v1`](docs/stage-7d2e.md) 的标准输入打开，每次保存后发送一行完整请求。长轨迹可加 [`"stream_trace":true`](docs/stage-16-session.md)，客户端仍需检查完整响应。下面两次都从初态运行，第二次复用计划并导出双 RTL。请求加 `"capture":true` 可在失败时收到含源码和激励的[独立错误包](docs/stage-7d2e.md#捕获并复现一个首错)。

```sh
target/release/xdl --session-v1 <<'EOF'
{"version":1,"top":"examples/blink/next.xdl","params":{"CLK_HZ":18,"BLINK_HZ":3},"sim":"examples/blink/short.jsonl"}
{"version":1,"top":"examples/blink/next.xdl","params":{"CLK_HZ":18,"BLINK_HZ":3},"emit":["v","sv"],"sim":"examples/blink/short.jsonl"}
EOF
```

单次编译时省略仿真选项默认生成带源码位置的 SystemVerilog。可选 `--emit v` 生成 Verilog-2001，或用 `--no-source-comments` 关闭 RTL 注释。`--emit map` 生成[双 RTL 位置表](docs/stage-rtl-map.md)，可追溯源文件、实例、位和驱动，核验时应使用同一组选项。LevelBridge 支持跨域检查、IR 查看和双格式 RTL。`--events` 会按[事件文件](examples/clocks/level.jsonl)给出的时钟电平重放，59 个观察点逐项检查。

上方 `--emit timing` 命令把端口属性、模块声明和板文件的三处约束合并成一个 20 ns 主钟。`--emit timing` 输出[主钟报告](docs/stage-6c.md#如何阅读报告)，列出所有来源及未约束的端口。报告仅核对源码约束，不执行静态时序分析。

[第五阶段验收结果与静态单文件构建](docs/stage-5.md#第五阶段结果)覆盖独立清单、14 个共同电路和故障注入。[6a 单域短测](docs/stage-6a.md#实测结果)、[6b 事件与复位](docs/stage-6b.md#实测结果)和 [6c 主钟声明](docs/stage-6c.md#实测结果)已验收。[7a 层次与增量编译](docs/stage-7a.md#验收结果)、[7b 约束随实例绑定](docs/stage-7b.md#验收结果)和 [7c 带队列的串口发送器](docs/stage-7c.md#验收结果)已通过。

[7d.1 性能剖析](docs/stage-7d1.md)已完成，六组负载逐拍对照 Rust、Icarus 与 Verilator。[工程清单实验](experiments/project_manifest/README.md)、[CPU 参考环境](experiments/rv32/README.md)和 [TPU 参考环境](experiments/tiny_tpu/README.md)可重放。[7d.2 前置验收](docs/pre-7d2.md)已完成双向接线、组合环诊断、双源仲裁、RV32 部件和两级有符号乘加。新增四组性能负载。[7d.2a 交互与批量传输](docs/stage-7d2a.md)、[7d.2b 采样与分配](docs/stage-7d2b.md)、[7d.2c 定宽运算](docs/stage-7d2c.md)、[7d.2d 执行计划](docs/stage-7d2d.md)、[7d.2e 常驻编辑与重放](docs/stage-7d2e.md)和 [7d.2f 综合验收](docs/stage-7d2f.md)已完成。解释器按展开后最大位宽选择 `u64`、`u128` 或 `BigUint` 并预编译操作。Rust 库可复用同一特化的计划，每次重放独立初始化。十组预解码内核对比优化前的配对耗时均降低超过 20%。完整回归建议显式批量输出，交互仍逐条响应。[7d.3 进程内 ORC](docs/stage-7d3.md)和 [7d.4 引擎选择与回归](docs/stage-7d4.md)已完成。[R2 多周期核](docs/stage-r2.md)已通过两份程序的六条路径核对。[R3](docs/stage-r3.md)已覆盖 RV32I 基础指令。

[双 RTL 映射前置](docs/stage-rtl-map.md)、[展开限额复测](docs/scale-baseline.md)、[R4a AXI4-Lite](docs/stage-r4a.md)、[R4b 参数化互连](docs/stage-r4b.md)、[R4c 单时钟 MCU](docs/stage-r4c.md)、[R6a.1 机器态与同步陷阱](docs/stage-r6a1.md)、[R6a.2 中断驱动系统](docs/stage-r6a2.md)和 [8a 四种输出对照](docs/stage-8a.md)已完成。可[生成百实例互连](experiments/interconnect/README.md#从仓库根复测)、[运行七外设轮询固件](experiments/mcu/README.md#从仓库根复测)、[复测异常处理和 MRET](experiments/machine/README.md#从仓库根复测)、[对照中断与轮询](experiments/interrupts/README.md#从仓库根复测)或[复测千实例集中器](experiments/irq_scale/README.md#从仓库根复测)。

**[N2 完整 4×4 计算顶层](docs/stage-n2.md)、[三组 DSP 与游程编码器](docs/stage-baselines.md)和[第一轮候选筛选](docs/stage-round1.md)已完成。** [8b 原生存储](docs/stage-8b.md)已通过 66 组元件和十组 MCU 固件复测。[N3 分块卷积](docs/stage-n3.md)已逐拍验证三组完整卷积、图像窗口和带 FIFO 的游程编码器。可[导出 12 文件工程](experiments/conv/README.md)重放。[第二轮候选筛选](docs/stage-round2.md)已完成十项公开对照，正式编译器和库接口保持不变。

[R5 同核换总线](docs/stage-r5.md)已完成。原 AXI4-Lite 与 AHB-Lite 寄存返回版的 789 个有序事件一致。直通版提前读取外设，保留了额外轮询与首差。[R6b 两级流水](docs/stage-r6b.md)已通过六组整机与 48 次硬件回放。可[导出独立工程](experiments/r6b/README.md)复测。五份本地固件在长等待下出现吞吐反转。

[R6c 的 DMA 与共享 RAM](docs/stage-r6c.md)已通过两款核的三份固件，覆盖争用、错误落地后重试和中断返回。可[导出 14 文件工程](experiments/r6c/README.md)复测。并发引擎另验收同 ID 与跨 ID 两笔在途。[N4a 轮询加速器](docs/stage-n4a.md)运行两个连续卷积任务，[R7](docs/stage-r7.md)验证缓存和 DMA 所有权。

[目标包](docs/stage-9a.md)、[可换原语](docs/stage-9b.md)、[三工艺角 STA](docs/stage-10.md)和 [iCE40 UART 布线](docs/stage-11.md)提供独立的工程入口。各例标明已核实时钟、覆盖缺项和物理验证范围。

[语言反馈清单](docs/language-feedback.md)跟踪 F01～F65，按[处理结果](docs/feedback-results.md)查看各项决定。[F15～F20](docs/language-feedback.md#补充反馈的验证边界)覆盖常量和局部类型、范围分析、关键字、硬件资源变化、逐位已知性及弹性组件。[F21～F24](docs/feedback-results.md)记录测试台名称、在途重启、外部工具故障和长轨迹内存。按[九类电路与四轮验证](docs/circuit-validation.md)检验普适性，[N3 复核](docs/language-feedback.md#n3-的复核结果)记录数值边界、银行复制、停顿和跨帧漏检。[第三轮](docs/stage-round3.md)保留独立迁移的失败与反例。[第四轮](docs/stage-round4.md)已完成 12 份 AI 首稿，独立真人评审暂不考虑。[标准库计划](docs/stdlib-plan.md)列出可复用组件和收录条件。具体协议、算法和设备行为留在领域库、工程或目标包。

- [RV32I 与总线](docs/rv32-plan.md)用 PicoRV32 和 Sail 对照。[Core32](examples/rv32/Core32.xdl) 已验证 38 种正常提交指令和 ECALL、EBREAK 两种外部停止行为，可[复测汇编、裸机 C 和随机程序](experiments/rv32/isa/README.md)。[XDL-SoC 计划](docs/rv32-plan.md#分步交付)覆盖机器态、外设、AHB-Lite 换总线、流水、AXI4 DMA、缓存和板级验证。
- [CoreAxi](examples/axi_lite/CoreAxi.xdl) 用 AXI4-Lite 访问行为 RAM 和 MMIO。另可通过[九拍示例](experiments/axi_lite/README.md#从仓库根复测)观察 XDL 桥与从设备直连后的读清零与响应阻塞。
- [TPU 与卷积](docs/npu-plan.md)已逐拍核对 [tiny-tpu 计算顶层](examples/tiny_tpu/TinyTpu.xdl)。RV32 固件驱动[分块卷积](docs/stage-n4a.md)及 [DMA](docs/stage-n4b.md)，另用 NVDLA 的直接卷积路径检验更大规模的设计。

[首个可用版本的系统验收](docs/roadmap.md#首个可用版本的系统验收)要求完整 MCU、带 DMA 的 TPU/NPU SoC 和多时钟 FPGA 实例。另按[大型工程规模计划](docs/scale-plan.md)分别检验编译、仿真、导出、时序和连续编辑成本。

## 设计和原型

[调研索引](docs/studies/README.md)汇总语言、厂商示例、EDA 源码与工程师反馈。

| 设计问题 | 进展 |
| --- | --- |
| 生成的 RTL 怎样对应源码 | [双格式源码注释与命名](docs/rtl-readability.md)已接入，默认开启 |
| 怎样写约束、避免漏查路径 | [单模块主钟](docs/stage-6c.md)和[层次时序报告](docs/stage-7b.md)支持 `@period(…)`、`timing` 和 `.xdlt`。参见[时序设计](docs/timing.md)与 [OpenSTA 反例](experiments/sta_probe/README.md) |
| 换器件和工艺如何分析 | 已采纳[器件与工具扩展、四级时序分析](docs/target-extensions.md)，附 [SG13G2 三个工艺角实测](experiments/sta_probe/ihp/README.md) |
| 怎样接入厂商原语与自研 IP | 已采纳[自动推断、抽象原语与厂商直连](docs/primitives.md)，附 [iCE40 复位优先级实验](experiments/primitive_probe/README.md) |

[时序与器件扩展路线](docs/architecture.md#时序与器件扩展路线)列出了各步验收条件。[实测表](docs/timing.md#现在能验证什么)区分 Rust 内置的单沿预算、目标包、OpenSTA 工程验证与 FPGA 布线。XDC 只核验了脚本参数，仍需 Vivado 验证实际生效范围。

[分频 Blink](examples/blink/next.xdl) 的核心如下。每拍所有寄存器都读取同一份旧状态，`tick` 是使能条件。

```text
let tick = count == HALF - 1
next count = tick ? 0 : count +% 1
next lit = tick ? !lit : lit
drive led = lit
```

## 生成 RTL 与网表

### Rust 直接输出

```sh
target/release/xdl examples/adder/next.xdl -P W=65 --emit rtlil -o target/adder.il
target/release/xdl examples/adder/next.xdl -P W=65 --emit gates -o target/adder.gates.il
target/release/xdl examples/adder/next.xdl -P W=65 --emit netmap -o target/adder.netmap.json
target/release/xdl examples/adder/next.xdl -P W=65 --verify-map target/adder.netmap.json --verify-rtlil target/adder.il --verify-gates target/adder.gates.il
```

`--emit rtlil` 保留宽位运算和状态。`--emit gates` 输出单比特通用逻辑、状态单元与用户模块。`--emit netmap` 同时追溯 SV、V 和两种 RTLIL 的源位置与文件摘要。生成不调用外部工具。读回、等价、整机与成本结果见 [8a 报告](docs/stage-8a.md)。[存储输出](docs/stage-8b.md)中，字级保留端口，门级展开为通用触发器与组合逻辑。器件映射另验。

### Python 原型对照

本节使用 Python 对照原型。在仓库根目录用 Python 3.10 或更高版本运行。原型仅依赖标准库，无需 Scala。

```sh
python3 -m experiments.syntax examples/blink/next.xdl
python3 -m experiments.syntax examples/blink/next.xdl -P CLK_HZ=12 -P BLINK_HZ=2
python3 -m unittest discover -s experiments/syntax -t .
```

第一条命令输出默认 50 MHz 时钟、1 Hz 亮灭周期的 SystemVerilog。第二条把半周期缩短为 3 拍。可加 `-o blink.sv` 保存输出。频率必须是正整数且可精确分频。

[第四阶段验收](docs/compiler-evaluation.md#第四阶段输出规划)覆盖下列四种输出。用 `--emit` 选目标，`-o` 只指定文件名。

| 选项 | 产物 | 适用场景 |
| --- | --- | --- |
| `--emit sv` 或 `--emit rtl` | SystemVerilog `.sv` | 默认输出，RTL 仿真、综合与审阅 |
| `--emit v` | Verilog-2001 `.v` | 使用 Verilog-2001 的下游工具 |
| `--emit rtlil` | 字级 Yosys RTLIL `.il` | 保留宽位运算与 RAM 端口，交给 Yosys 继续综合 |
| `--emit gates` | [通用门网表](docs/gates.md) `.gates.il` | 直接检查单比特门、触发器和锁存器，存储器按位展开 |

```sh
python3 -m experiments.syntax examples/blink/next.xdl --emit v -o blink.v
python3 -m experiments.syntax examples/storage/fifo.xdl -P D=3 --emit rtlil -o fifo.il
python3 -m experiments.syntax examples/storage/fifo.xdl -P D=3 --emit gates -o fifo.gates.il
```

两种 RTL 在模块头显示源文件，行尾的 `// xdl:11:27` 表示 XDL 第 11 行第 27 列。可加 `--no-source-comments` 关闭。Verilog 的 `count$add` 表示为 `count` 产生的加法中间值。

两种 `.il` 都直接从 XDL 硬件图生成，均可由 Yosys 的 `read_rtlil` 读回。详见[冷启动、单次编辑与硬件成本实测](docs/backend-measurements.md)。

## 查看硬件 IR

三种语法共用[带类型的硬件 IR](docs/ir.md)。可用下面的命令检查参数展开后的位宽、操作数、时钟域和源码位置。默认仍输出 RTL。

```sh
python3 -m experiments.syntax examples/adder/next.xdl -P W=65 --emit ir
python3 -m experiments.syntax examples/clocks/level.xdl --emit ir
```

## 组合多个模块

[三层 Pair 工程](docs/stage-7a.md)把同一个计数器特化为两种位宽。输入和参数按名字绑定。第一条命令输出完整的层次 RTL，追加 `--emit signature` 查看顶层接口，追加 `--emit ir` 查看实例连接。

```sh
target/release/xdl examples/hierarchy/Pair.xdl \
  --lib examples/hierarchy/Lane.xdl --lib examples/counter/next.xdl
printf '%s\n' '{}' '{}' '{"params":{"W":16}}' | \
  target/release/xdl examples/hierarchy/Pair.xdl \
  --lib examples/hierarchy/Lane.xdl --lib examples/counter/next.xdl --session
```

第二条命令在[同一个进程](docs/stage-7a.md#连续编辑)中连续编译三次。先构建全部 5 份定义，再全部复用，最后改宽度只重建 3 份。用 `python3 -m experiments.stage7a --compiler target/release/xdl` 核对双格式 RTL、解释器、64 路状态隔离和编辑恢复，需 Icarus 和 Yosys。[Python 原型](docs/modules.md)保留原始对照。

### 检查板级预算和实例要求

```sh
target/release/xdl examples/hierarchy/Pair.xdl \
  --lib examples/hierarchy/Lane.xdl --lib examples/counter/next.xdl \
  --timing examples/timing/Pair.xdlt --timing examples/timing/wide.xdlt \
  --emit timing
```

[板文件](examples/timing/Pair.xdlt)定义一个 10 ns 主钟，四个子实例按接线共享它。[宽路要求](examples/timing/wide.xdlt)只检查 `Pair.wide`。输出 `a` 的 8 位预算均为 −0.3～1.6 ns，`rst`、`en_b` 和 `b` 仍未约束。只改外置预算可在会话中复用全部硬件。详见[报告、冲突定位与复测](docs/stage-7b.md)。

### 运行带队列的串口发送器

[UartTx](examples/uart/UartTx.xdl) 把两槽队列接到单时钟 8N1 发送器。默认每位 3 拍，以下短测先送 `00`，再送 `ff`。第 30～32 拍保持停止位高电平，第 33 拍开始下一帧。

```sh
target/release/xdl examples/uart/UartTx.xdl --lib examples/fifo2/next.xdl \
  --sim examples/uart/short.jsonl
```

[完整验收](docs/stage-7c.md)在每位 3 拍和 8 拍两档复查背压、同拍出入、帧中复位、停止位故障以及编辑恢复。解释器、两种 RTL 和综合后的通用网表共用一套独立预期。

## 时钟与复位

`next` 只定义状态如何变化。触发条件写在 `sync rising(clk)`、`sync falling(clk)` 或[具名域](examples/clocks/level.xdl)上。高低电平透明锁存用 `latch high(gate)` 或 `latch low(gate)` 配合 `follow`。同一状态在双沿更新的 `both` 目前仅供行为仿真，默认生成 RTL 会报 `E_TARGET`。

[同钟层次](docs/clocking.md#单钟层次复位)可以在具名域中用 `reset async low(rst_n)`。下面的三级流水线短测在时钟不动时断言复位，释放后等到下一个有效沿再采样。最后三项需要 Icarus Verilog 和 Yosys。

```sh
target/release/xdl examples/async_hierarchy/Pipeline.xdl --lib examples/async_hierarchy/Stage.xdl --events examples/async_hierarchy/short.jsonl
target/release/xdl examples/clocks/level.xdl --emit sv
target/release/xdl examples/clocks/both.xdl --sim-rtl
python3 -m experiments.stage6b --compiler target/release/xdl
python3 -m experiments.syntax.check_edges
python3 -m experiments.syntax.check_clocks
```

## 存储与跨时钟传输

[第三阶段](docs/storage.md)提供[掩码 RAM](examples/storage/ram.xdl)、[同步 FIFO](examples/storage/fifo.xdl)、[事件确认桥](examples/storage/event.xdl)和[异步 FIFO](examples/storage/async_fifo.xdl)。同步队列支持深度 1 和非二次幂。跨域队列采用格雷指针，要求深度是至少 2 的二次幂。跨域通道共用外部复位，各域独立同步释放，复位丢弃在途项。

```sh
python3 -m experiments.syntax examples/storage/fifo.xdl -P W=17 -P D=3
python3 -m experiments.syntax examples/storage/async_fifo.xdl -P D=8 --emit ir
python3 -m experiments.syntax.check_ram
python3 -m experiments.syntax.check_fifo
python3 -m experiments.syntax.check_channels
python3 -m experiments.syntax.check_storage_netlists
```

后四条命令需要 Icarus Verilog 与 Yosys。最后一条把同一批独立激励送入综合后的通用网表。

## 仿真与跨后端验收

[本机仿真](docs/native.md)用 Clang 编译可重复调用的二态模型，适合有确定初态的单模块批量仿真。该本机后端未覆盖四态读值、存储器、层次实例和跨域队列。单时钟层次实例另可用 Rust 解释器重放。[代理修复实验](docs/agent-trials.md)保留了题目、首稿和独立激励。

```sh
python3 -m experiments.syntax.check_formats
python3 -m experiments.syntax.check_lowering
python3 -m experiments.syntax.check_native
python3 -m experiments.agent_trials --target v
```

前两条用 Icarus 和 Yosys 分别检查两种 RTL 和两种 `.il`。第三条需要 Linux、支持 C23 `_BitInt` 的 Clang 和 Icarus。最后一条用 Icarus 重放三份代理首稿。

## 复查选择

[十四种电路的逐项结果](docs/syntax-results.md)链接全部 42 份源文件，给出参数、改动成本、综合单元数和测量范围。外部回归需要 Icarus Verilog 和 Yosys，当前验证版本为 12.0 与 0.52。

```sh
python3 -m experiments.syntax.check next clocked step
python3 -m experiments.syntax.verify_rtl next clocked step
python3 -m experiments.syntax.equivalence
python3 -m experiments.syntax.probes
python3 -m experiments.syntax.measure
```

| 要了解的内容 | 入口 |
| --- | --- |
| 候选文法、时钟、位宽与错误 | [语法草案](docs/syntax.md) · [评估计划](docs/syntax-plan.md) |
| 类似语言、已有工具和踩坑记录 | [相近项目](docs/related-projects.md) · [Chisel 与 SpinalHDL 的教训](docs/hdl-lessons.md) |
| 代理协作与编译器路线 | [工程方法](docs/ai-engineering.md) · [后端评估](docs/compiler-evaluation.md) · [协作指引](AGENTS.md) |

器件映射和 STA 用外部工程入口。已测的实现后路径见[UART](docs/stage-11.md)与[双域 MCU](docs/stage-r8-board.md)。跨域和板级 I/O 未签核。完整四态本机仿真与跨进程缓存仍待验证或实现。

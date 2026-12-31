# 8b　原生存储

**8b.1 至 8b.4 已通过。** Rust 工具链支持同域 ROM、RAM 和同步 FIFO。[三字 ROM](storage.md#rust-存储与镜像)可直接运行。十组原固件经整机复验，下一项是 [N3 分块卷积](npu-plan.md#让整个系统算完一层)。

| 次序 | 交付 | 退出条件 |
| --- | --- | --- |
| 8b.1 已通过 | 独立 RAM 与 FIFO 预期、固件镜像与事务、Rust 端口执行器 | 45 组 RAM、21 组 FIFO 的底层存储、十组 MCU 事务及完整初末态一致。查复位、读写同址、未知位、越界、宽度和故障 |
| 8b.2 已通过 | 解析、类型化硬件图与镜像依赖 | 存储、读写端口、时钟和位宽有各自源位置。拒绝多驱动、错误地址宽度、跨域和不完整初值。区分注册读和组合读的环。镜像内容变化触发必要重建并与干净构建一致。缺少实现的目标明确拒绝 |
| 8b.3 已通过 | 层次仿真和四种输出 | 用相同 66 组样例直接编译 Xumi。逐实例独立状态，沿前后与已知位一致。双 RTL 和字级保留端口，门级只含允许单元。复跑综合、变异和映射。未初始化位不能交给纯二态路径后假报一致 |
| 8b.4 已通过 | R4c 与 R6a.2 整机 | [原地址与固件](rv32-plan.md#分步交付)不变。按原拍号或协议事件比对取指、响应、副作用、中断、保护区和全部 RAM。复测镜像更新、回滚、冷暖编辑和适用引擎。全部通过后进入 N3 |

## 8b.2 前端和镜像依赖

从 [ROM 最小示例](storage.md#rust-存储与镜像)开始。`a9e1356` 接入语法、硬件图、增量项目和各目标。`init CODE` 引用显式输入，同一份源文件可以配不同固件。沿 [IR](ir.md#rust-中的存储节点) 可以查到字宽、深度、域、端口操作数和镜像来源。

- [前端](../tests/storage_front.rs)接受原有 45 组 RAM、21 组 FIFO。拒绝缺失或重复端口、跨域连接、地址位宽不符和零深度。`read_now` 的地址可以形成跨层组合环，`read_old`、`read_new` 在沿上采样，允许反馈。
- [镜像和缓存](../tests/storage_cache.rs)区分未初始化 RAM、全零 RAM 与只读 ROM。替换同名镜像时只重建使用者及其祖先，另一个分支继续复用。第二份镜像出错后恢复输入，仍命中最近一次成功构建。`29e324b` 让 `Build::images()` 只读，修改通过 `Project::build_with_images` 进入。
- [会话与重放](../tests/storage_session.rs)验证命令行、两种常驻请求和离线错误包，覆盖恢复、篡改和文件别名。`a3907c7` 补查校验时的硬链接。`1c4d428` 的[四路定位](../tests/storage_maps.rs)核对声明、控制、逐字根与产物。修改注释也会使旧映射失效，硬件内容可以不变。

## 8b.3 仿真与四种输出

`6abcda1` 的解释器按需读取数值和已知位。组合读在地址变化和有效沿提交后重新求值，注册读与状态更新都先取样再提交。[层次用例](../tests/storage_hierarchy.rs)让后声明的 ROM 同时驱动两个子实例的地址、数据和掩码，只写其中一个。旧计划、换镜像与缓存命中均从各自初值出发。`412fc5d` 修正了层次内联后将子模块诊断标到顶层文件的问题。

| 路径 | 独立检查与结果 |
| --- | --- |
| [事件及隐式沿](../experiments/stage8b/simulation/README.md) | 66 组共 12,621 拍，两种事件格式各 25,242 次。按独立预期检查 12,570 个沿前和 12,621 个沿后样本。沿后 154 个部分未知、75 个整字未知。8 个故障均命中首差。另查下降沿、双实例和跨 64 / 128 位的写入 |
| `--sim` 和 ORC | FIFO 7,230 拍通过。45 组无镜像 RAM 的首个可见未知值均报 `E_UNINITIALIZED`。ORC 对 66 组都明确返回 `E_TARGET`，未执行 JIT 存储重放 |
| [双 RTL、字级和直接门级](../experiments/stage8b/hardware/README.md) | 四种输出各在综合前后通过同一组 12,621 拍和 8 个故障，64 次首差均符合预期。双 RTL 和字级各保留 66 个 1R1W 存储。直接门级将阵列展开为 3,172 个使能触发器，另查阵列外状态和单元白名单 |
| [编辑和资源](../experiments/stage8b/resources/README.md) | 8 位 RAM 深度 3 → 5 → 3，各目标综合后增加再去掉 16 个触发器，组合单元相差 43 或 48。只改一个初值，结构计数相同而四份文件的摘要均变。4 次旧映射、16 份旧文件均被拒绝 |
| [全已知轨迹成本](../experiments/stage8b/cost/README.md) | 两侧预写满 256 字，各计 16,640 拍。带镜像路径关闭节点跟踪，两侧均保留存储字掩码。四批各 101 对，开启跟踪的逐对耗时增量中位数为 4.08%～10.37%。各批均在波动范围内，无法判定稳定开销 |

**容量与边界。** 每份镜像限制单字 1,048,576 位，解码槽估算上限为 64 MiB。解释器按全部展开后的实例合计估算 64 MiB。双 RTL 限制字宽与深度分别可用有符号 32 位表示。两级直出还要求阵列总位数在有符号 32 位范围，并受每定义 1,048,576 位[展开预算](../src/rtlil.rs)约束。门级需为每一行的写地址译码计费。综合用 Yosys 通用单元，器件原语推断和布局布线另验。

[未知地址反例](../experiments/stage8b/unknown_address/README.md)单独复核。有效地址已知时才逐位对照综合结果。用未初始化位索引 ROM 时，解释器保守地把全字标为未知，综合器可能合并相同位或将地址化简为常量。

## 8b.4 原生存储整机

[整机生成器](../experiments/stage8b/system/README.md)用 [BootRom](../examples/storage/mcu/BootRom.xum) 和 [ScratchRam](../examples/storage/mcu/ScratchRam.xum)接回原 MCU。控制器、取指、访存、写入与应答在 Xumi 内闭环。保留原固件、地址、外部输入和观察拍号。两个端点各 256 × 32 位，复位不清 RAM。程序结束后附加 256 拍复位扫描，复用各自唯一的组合读口，覆盖所有未写位置和保护区。扫描逻辑计入硬件。

| 固件 | 原执行拍 | 额外扫描拍 | 取指 | RAM 读 / 写 | 第二主机错误 |
| --- | ---: | ---: | ---: | ---: | ---: |
| R4c 六组 | 8,233 | 1,536 | 642 | 7 / 13 | 21 |
| R6a.2 四组 | 6,926 | 1,024 | 652 | 0 / 48 | 0 |

- [解释器与端点归档](measurements/storage-system.json)由 `88f499c` 固定。重建 ELF 后逐拍核对总线握手、指令提交、中断、APB 副作用和外设输出。原固件只做整字写，两个独立端点各增加 102 拍，覆盖非零初值、16 种字节选通、未对齐、越界、ROM 拒写和复位保持。除解释器外，这两个序列也分别在四种输出综合前后重放。
- [硬件归档](measurements/storage-system-hw.json)由 `e725116` 固定。每种格式在综合前后分别核对 15,159 个固件拍和 2,560 个扫描拍，共 40 件产物、80 次回放。双 RTL 和字级确认 1R0W ROM、1R1W RAM 与初值。直接门级查 ROM 常量和 8,192 个 RAM 使能触发器。[综合复查](../experiments/stage8b/system_hw/README.md#本轮对照)将基本配置中多出的 7 个触发器追到两个状态机的重编码。
- [八步会话](../experiments/stage8b/system/edits.py)交替测试中断和轮询程序、保护字编辑、镜像末行损坏与恢复。程序变更只重建 `BootRom` 和顶层，数据变更只重建 `ScratchRam` 和顶层。错误同时指向数据第 256 行和存储声明。恢复至上次成功输入后复用计划。冷暖结果、双 RTL 和诊断逐条对照。保留[单次编辑时间](measurements/storage-edits.json)，不能由此估算稳态加速比。
- 只覆盖原互连的单笔请求、同拍写地址和数据、次拍应答。外部刺激按原轨迹重放。未验任意 AXI 反压、拆分写或任意输入形式等价。10 ns 主钟仅查绑定，未运行器件 STA。十组显式 ORC 请求均在首个样本前拒绝。

## 8b.2 至 8b.4 复测

先构建默认版，另按 [7d.3](../experiments/stage7d/README.md#7d3-进程内-orc) 准备 LLVM 21。完整回放需要 Python、Icarus、Yosys、GNU time 和 RV32 固件工具链。可用下面的后两条命令检查已有归档。给最后一条加 `--compiler target/release/xumi` 可额外核对全部导出文件。检查归档不会重新综合或仿真。

```sh
cargo build --release --locked
cargo build --release --locked --features llvm-orc --target-dir target/8b-orc
python3 -m experiments.stage8b.simulation --orc target/8b-orc/release/xumi
python3 -m experiments.stage8b.hardware --compiler target/release/xumi --jobs 4
python3 -m experiments.stage8b.system --build --hardware --orc target/8b-orc/release/xumi
python3 -m experiments.stage8b.system_hw --compiler target/release/xumi --jobs 4
python3 -m experiments.stage8b.system.report --hardware docs/measurements/storage-system-hw.json
python3 -m experiments.stage8b.system_hw --check docs/measurements/storage-system-hw.json
```

**修订与复验。** 硬件回放与解释器归档使用 `a3907c7` 的两份 release。`29e324b` 包含随后补的定位和只读快照修复。用该修订重新跑完 66 组存储的仿真与硬件、十组固件的解释器和两个独立端点。仿真和整机报告仅程序摘要不同，存储硬件 `designs` 摘要不变。整机四种输出重新导出后，40 份文件的字节数和 SHA-256 全部相同，沿用已回放的综合前后记录。

默认与 LLVM 构建的 Rust 测试分别通过 264 项和 283 项。每份构建默认跳过的三项展开边界与两项向量测试另验。格式、两版 Clippy、[第五阶段](stage-5.md) 52 项和双 RTL 扩充集均通过。另复测 [8a 小电路](../experiments/stage8a/SMALL.md) 36 组、3 个变异和 N2 首块 34 个事件。

## 8b.1 如何复测

从仓库根执行。短测需要 Rust 和 Python 3.10+。完整复测还需 Icarus、vvp、Clang、LLD 和 LLVM 工具。两条命令均在临时目录导出独立激励，显式执行两项依赖导出集的 Rust 测试，结束后删除临时文件。单独执行 `cargo test` 默认跳过这两项。

```sh
python3 -m experiments.stage8b
python3 -m experiments.stage8b --full
```

## 存储端口

以下是 8b.1 的独立基线。

[Rust 实现](../src/sim/memory.rs)与[单元测试](../tests/storage_port.rs)在 `30f9f9b`。一个实例持有一份数组和一个同步读结果。`output` 观察信号，`edge` 在调用方指定的有效沿原子地提交一次更新。读地址、写地址、使能、写入数据和掩码为已知值。数据与已知位分别保存，未知位的数值占位固定为零，比较时必须同时查已知位。

- 同步读关闭时保持结果。读旧值在写之前取样，读新值在掩码合并后取样。组合读按当前地址重新观察，无使能。已知越界读为零，越界写忽略。复位阻止写入、清同步读结果并保留数组。
- ROM 必须有完整镜像且拒绝写入。RAM 可以无镜像，初始各位未知。带镜像时分别检查深度和每个字的宽度。镜像复制到实例，外部修改不会改变已运行的实例。更换镜像后新建实例与自动使缓存失效是两项试验，后者由 8b.2 单独验证。
- 复用 `u64`、`u128`、`BigUint` 三种表示。额外检查 128 位顶位和 257 位跨字掩码。当前每个端口限制槽数组大小和两份位数据的估算值各为 64 MiB，大整数另受解释器 1,048,576 位上限约束。限额用于拒绝异常分配，不能推算进程峰值、器件面积或电路容量。

## 实测结果

| 独立输入 | Rust 对照 | 通过范围 |
| --- | --- | --- |
| [45 组 RAM、21 组 FIFO](../experiments/stage8b/storage/README.md)，`6d95856`、`49c9c8d` | [`7e44b9b`](../tests/storage_vectors.rs) | RAM 5,391 拍，FIFO 7,230 拍。12,570 个沿前和 12,621 个沿后样本逐位匹配。51 个首拍没有已定义的沿前输出。组合读首拍仍查未知位 |
| [十组 MCU 固件](../experiments/stage8b/mcu/README.md)，`20d4d0f`、`1b16782` | [`191c5b8`](../tests/storage_mcu.rs) | 从 15,159 拍整机参考提取 1,294 笔 ROM 读、7 笔 RAM 读和 61 笔 RAM 写。重放 11 次复位，逐字核对 1 KiB ROM 和 1 KiB RAM。独立审阅的字节和重建 ELF 的导出相同 |

同步 FIFO 用测试侧的计数与指针驱动组合读 RAM，独立模型按队列判定。满队列同时出入时沿前交付旧队首，沿后再见新值。原 Python 双 RTL 各验证 66 组和 8 个故障，包括第三拍部分写同址时旧值 `xxxxxxxx` 与新值 `x1x1x1x1` 的区别。Rust 端口另验证错误冲突策略、错已知位、错沿前值、跳拍、漏项和阻塞时改载荷，8b.3 再通过 Rust 编译路径注入上述八个源码故障。

MCU 原固件只做全字写。重启后又写次字再读，无法单凭固件检出复位清空。另用四个字节通道、掩码交错和复位前后读取检验保持。端口对照只重放已接受的访存，21 次第二主机错误由原系统参考独立核查。CPU、AXI 适配器、存储端口推断、网表与引擎选择分别由后续阶段验证。

## 8b.1 回归记录

以 `7e44b9b` 的 Rust 源码重新构建默认和 `llvm-orc` 两个 release。以下检查均通过。

- 默认 `cargo test --locked --all-targets` 通过 223 项。5 项默认跳过的测试另行执行，包括上面的两组导出集和 `cargo test --locked --test expansion_limits -- --ignored --test-threads=1` 三项规模边界。带 `llvm-orc` 的构建通过 242 项，另验两组导出集。两次端口对照都直接调用 Rust 库，未经过 JIT。`cargo fmt --check` 和两种构建的 Clippy 均通过。
- [第五阶段](stage-5.md)完整运行 52 项检查。扩充集的 SV 和 V 各重放 36 组共 3,746 向量、190 个嵌套样本和 38 个拼接宽度样本。另用默认 release 短测原 R4c 基本配置 744 拍、原 R6a.2 中断配置 1,761 拍与 N2 首块 34 个事件，系统仍沿用原有配置。
- [四个显式工程](stage-baselines.md)重新运行十路径。去掉两份可执行文件自身的摘要，功能 JSON 与各自归档逐项一致，包含变异首差、源位置、输出摘要与综合统计。未重测历史时间样本。[第一轮筛选](stage-round1.md)用新构建复跑 45 项单测和全部 9 个运行任务。

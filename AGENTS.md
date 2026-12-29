# XDL 仓库协作指南

XDL 是一门独立的参数化硬件描述语言。**让工程师能直接读懂硬件行为，让 AI 能以低成本构造、修改、验证和优化电路。** 目标是缩短从一次编辑到拿到可信结果的时间。生成可综合 RTL、直接输出门级网表和仿真都是核心性能目标。

评审一项改动时，先问：能否更早发现错误？复杂电路是否更容易写对？功能正确时，能否看出多余的硬件和过长的路径？用实际修改、独立预期和硬件结果回答，不能用代码更短或编译更快代替。

## 根本规则

**随项目演化同步维护本指南。** 修改语言、工具、目录、验收流程或项目决策时，在同一次工作中核对并更新受影响的 `AGENTS.md` 条目、命令和链接。发现过时或冲突的指引就及时修正或删除，不得长期保留。仍有追溯价值的旧做法移至 `docs/`，注明适用修订，避免被当作当前规则。

**普适性优先。** 提出或评审任何语言候选时，先脱离具体应用，说明它定义了什么硬件行为、解决了什么共性问题，以及现有机制为何不足。无法独立于特定用途定义的能力不得进入语言核心。不得在语法、IR、仿真或后端为特定工程添加语义特例。

- **语言**定义跨领域共用的类型、展开、连接、时序与状态等硬件语义。只有普通 XDL、库和工具无法同等表达或检查的共性缺口，才考虑扩展核心。
- **标准库**用公开的语言机制组合可跨领域复用的组件。参数合法性与验证覆盖分开。用 `where` 限定硬件结构或算法确实要求的关系，用可选的 [`@verified`](docs/stage-91-parameters.md) 标注验证覆盖。不得仅因缺少验证样本拒绝其他合法参数。接口必须交代位宽、时序、额外状态、资源代价和副作用。编译器不得按库名或模块名赋予特殊语义。
- **库与组件统一命名。** 仓库新建的源码库按 [标准库示例](stdlib/README.md)统一使用小写 `snake_case`，包括逻辑键各段、库声明、公开和私有组件、实现文件名与示例中的库简称。组件名不加 `X` 前缀，文件名与模块名一致。库键末段为保留字时用合法简称，如 `import common.module as cells`。这是仓库约定，不限制用户自定义库的标识符。改名时同步更新导入、索引、调用、示例和迁移说明，历史重放绑定原修订。
- **工程实现**决定具体功能、策略、结构和性能取舍。专用实现先留在工程中，领域内复用可提取为可选库，跨领域复用再按[标准库计划](docs/stdlib-plan.md)评估。生成和诊断交给工具，器件原语与时序模型交给目标包。

**单个 `xdl` 必须能独立编译和仿真。** 在目标系统的基础运行库上，普通 XDL 工程只需一个 `xdl` 可执行文件、工程输入和[显式指定的依赖](docs/architecture.md#外部依赖与构建工具)，即可完成检查、编译和解释仿真。不得强制依赖 Python、`xdl_tools`、特定构建工具或包管理器。可选 JIT 和外部 EDA 流程的依赖单独验收。

**持续验证独立运行。** 将无 Python 隔离测试列为长期架构验收项。变更运行时依赖、库加载或交付方式时，以及发布前，在不含 Python、`xdl_tools` 和源码仓库的隔离环境中，用候选 `xdl` 直接编译带库依赖的多文件工程，核对生成的 RTL、网表和逐拍仿真结果。

**模块自包含，依赖显式。** 记录、枚举、方向接口、常量和纯函数在所属模块内完整定义。禁止通过头文件、声明片段拼接或前置声明共享这些定义。同目录、同库或同一工程不赋予其他模块隐式可见性。普通源码库的复用单位是模块，同库可显式例化私有模块，跨库只通过公开模块及具名端口连接。保留参数化、模块内局部定义与现有模块导入。

**按变化原因决定复用。** 两处实现相似时，先分别验证“必须一起改”和“只改其中一处”。独立变化的规则允许局部重复。确实需要共同维护的电路优先封装为模块。调整边界时核对接口分组和方向、外部端口顺序、实例与状态路径、硬件成本及增量失效范围。见[第 92 阶段反向试验](docs/stage-92-sharing.md#反向试验)。

**正式与试用隔离。** 试用组件只放在 `experiments/`，用显式目录接入。默认目录、正式库清单和发行包均不得带入试用组件或依赖。参数承诺在普通 XDL 中检查。正式器件验证采用与实际原语、端口、初始化和时钟行为对应的完整可执行数字模型，任何适配、缺项或未测路径都须另列。报告性能超线时给出受影响的用户操作、基线、实际等待、变化量、是否跨窗口复现及功能影响。

**提案必须说明归属与替代方案。** 在[反馈清单](docs/language-feedback.md)登记显式写法、故障与证据。新语义正式采纳前按[四轮验证](docs/circuit-validation.md#四轮验证与收录条件)通过最小正反例、至少两个不同领域的工程、未参与设计的保留工程以及独立 AI 修改。第四轮真人评审因没有独立参与者暂不考虑，不排期、不作为推进条件、不计入通过。保留人工可读性和可排查性目标，不从 AI 或自动回放推断人类效率。按抽象实际解决的问题区分用途，核对电路行为、硬件代价、可读性与迭代效率。证据不足时保留实验或退回库和工程，不以实例数、代码缩短或单一项目的收益代替普适性。

## 已确定的边界

- **同一程序，独立于厂商。** 编译和解释执行共用一个 `xdl` 可执行文件、前端和硬件 IR。普通 XDL 的检查、解释、双 RTL 和通用网表输出无需厂商包或 EDA 工具。厂商原语全部由扩展包提供，工程可在仓库内自定义包，与厂商包使用同一套接口和校验。新增厂商、器件或原语不得在编译器、解释器或通用工具中添加专用分支。见[架构边界](docs/architecture.md#厂商独立与单程序交付)。
- **外部依赖显式传入。** 只有随工具链交付的标准库可以约定默认来源。其他源码库和扩展包必须指定路径，包括工程内自定义包与传递依赖。构建工具或包管理器负责发现、获取与选版。Rust 驱动可直接读取显式指定的扩展包，沿清单声明的路径解析并验锁。`xdl` 编译与解释共用已指定的文件和逻辑绑定。禁止隐式搜索目录、读取全局包缓存或在核心执行包脚本。见[依赖边界](docs/architecture.md#外部依赖与构建工具)。
- **脱离 Scala。** XDL 自己定义语法、类型、参数展开和时序语义。构建与使用核心工具链不依赖 Scala、sbt 或 Scala 编译器插件。Chisel、SpinalHDL 可作研究和外部对照。
- **语义先于优化。** 任何提速都要说明输入、检查强度和可观察行为是否相同。分别衡量编译耗时、仿真速度和生成电路的面积与时序。
- **性能比较同时报告冷、热路径。** 参照[四语言对照](docs/hdl-review.md)，分开报告新进程全量构建、常驻进程首次请求和预热后的修改，写清复用了哪些产物、从哪里计时、验到哪一步。重复启动 CLI 单列，缺少常驻数据时标为未测。
- **遵循[正式架构](docs/architecture.md)。** Rust 与独立硬件 IR，保留直接 RTL、网表输出和解释、ORC 两条仿真路径。CIRCT 可选。器件时序与原语通过扩展接入。原型和后端默认值不决定语言语义。

## 性能设计原则

新增或修改编译与仿真接口时遵循以下原则。跨版本比较须注明程序修订和工作负载，参照[开发版性能验收](docs/development-validation.md)。

- **区分执行索引与对象身份。** 在同一硬件图或执行计划内用稳定的整数索引访问节点和状态。名称、实例路径和源码位置保留在映射表中，供诊断和导出使用。跨编辑匹配依据对象语义、特化参数和实例路径，不能依赖局部编号。
- **提前确定类型与位宽。** 在编译和展开时解析引用、确定运算与连接位宽，明确扩展、截断和溢出规则。为定宽运算和超宽值保留同一套语义。
- **分离模型与状态。** 同一特化可共享执行计划和已编译代码。每个实例独立持有寄存器、存储和时钟历史。按依赖使缓存失效，编辑后从复位重放。
- **分离仿真核心与输入输出。** CLI 和 JSON 编解码留在接口层。核心接口支持单步和批量执行，批次边界不得改变状态、采样顺序或首错位置。
- **解释器与 JIT 共享硬件语义。** 统一旧值采样、同时提交、复位、未知值和错误处理。分别对照独立预期。记录实际引擎、支持范围及回退原因，保留无需外部 LLVM 的单文件运行路径。

## 当前入口

[编译期计算](docs/compile-time.md)用 `/` 精确整除，取整用 `$floor_div`、`$ceil_div`。用 `$uint_bits(n)` 求非负整数的最小无符号宽度，`$packed_width(T)` 查类型布局。派生尺寸写在参数列表末尾的 `const`，不对外开放覆盖。同一规则有不同实参时用模块内 `const fn`，不把硬件 `fn` 当作常量函数。方法、名称和类型不跨模块隐式共享。改动时运行 `cargo test --locked --test constant_math --test constant_sessions --test derived_parameters --test const_functions --test packed_width`，核对热编辑后的实际参数、源码位置、预算与四种输出。

[第 103 阶段本地候选](docs/stage-103.md)与[私有发行版 1.0.1](docs/1.0.1.md)的程序版本号相同。用包内修订和[签收记录](docs/stage-103-delivery.md)区分。升级或回退按[迁移指南](docs/stage-103-delivery-upgrade.md)一起切换调用方、库根和锁。改正式组件先运行 `python3 -m xdl_tools catalog check --std --compiler target/release/xdl`，再用新根跑[调用与硬件复验](docs/stdlib-plan.md#如何从清单选到可用实现)。历史用例使用各自冻结的源码和目录，不能把旧结果当成新根的验收。

做[工程预览与候选验收](docs/release-checklist.md)时按[分层检查](experiments/stage77/README.md)核对解包后实际执行的程序摘要。跨构建、历史归档、受控拒绝和可选环境的结果分别报告。改绑定位置时同时验证逻辑 connections 和物理 bound_connections。做大规模回放和计时前注意其他并发构建，保留超时与相同预算的复跑。

改[接收侧恢复策略](docs/stage-67.md)要按外部实际副作用判断，保留结果未决的操作。改[单端口写入对照](docs/stage-68.md)要同时核对接受、实际有效沿与落地，不凭最终读回认定无重复。运行 `sh experiments/stage67/recheck.sh target/release/xdl`，见[依赖](docs/stage-68.md#从仓库根复测)。核对[常量输出](docs/stage-67area.md)时单列首次复位前的未知值、未用输入及动态缺失。

改[单侧热重启](docs/stage-65.md)时分清本地业务、队列与在途确认的保留范围，分别核对交付和恢复。改[物理 RAM 时序或回放](docs/stage-66.md)时逐脚区分原始工具值、器件表与估计，分开检查写入接受和物理落地。从根运行 `sh experiments/stage65/recheck.sh target/release/xdl`，依赖和返回码见[联合复测](docs/stage-66.md#从仓库根复测)。

改[同步复位预算](docs/stage-63.md)先跑 `cargo test --locked --test reset_budget --test io_budget --test timing_hierarchy`。按控制接线检查使用域和沿，分清逻辑负载、物理路径和异步恢复移除。改[双时钟缓冲与重启](docs/stage-64.md)另查停钟、同时沿、排空后的奇偶相位和取消归属。按[复测入口](docs/stage-64.md#从仓库根复测)运行 `sh experiments/stage63/recheck.sh target/release/xdl`，分别核对数字模型、未建模项和时序结论。

改[时序包](docs/stage-57.md)复跑长周期、真实负裕量和漏路径反例，按原始路径时间与报告逐项核对。[双主钟覆盖](docs/stage-61.md)另查每个域、同步复位预算和有效例外。改[多路流水绑定](docs/stage-58.md)须覆盖暂停、复位和逐级移出。改[器件映射](docs/stage-59.md)须对照逐级声明和移位写法。外部工具成功退出、末尾结构检查通过仍可能产生恒零输出，须核对真实驱动和[独立回放](docs/stage-60.md)。评估[参数化状态](docs/stage-62.md)时核对初始未知位、推进沿和中间级的额外逻辑。

改[原生扩展](docs/stage-55.md)先跑 `cargo test --locked --test extension_scope --test extension_session --test extension_binding`，再按[联合复测](docs/stage-55.md#55d-验收与复测)检查隔离交付、锁互认、双 RTL 与独立物理模型。`--device` 随仿真请求只校验绑定并执行 XDL 行为，不能据此判定外部模型通过。

改[源码根或来源图](docs/stage-54roots.md)先跑 `cargo test --locked --test library_roots --test source_graph`。改[工程扩展](docs/stage-54project.md)用 `python3 -m unittest discover -s experiments/stage54project -t .`，再按[合并复测](docs/stage-54.md#合并复测)验证。新增原语用[显式包](docs/stage-54contract.md)，不要在核心、命令分发器或标准库按厂商加分支。分开检查源码权限、物理引脚和数字模型，功能等价也可能掩盖错接。

复核 [iCE40 引脚、UP5K 一拍乘法或 DSP 路径](docs/stage-53.md)用[统一复测](docs/stage-53.md#统一复测)。先区分仿真语言模式和实际硬件，再按原语精确配置、寄存器边界和布线检查。原工具缺失的频率与独立器件库计算分列，禁止由外部延迟推断内部最小周期。改变网表或引脚须重新布局布线。

Rust 默认支持[记录、枚举、组合函数、静态生成与方向接口](docs/syntax.md#rust-具名数据与参数化结构)。修改这些语义时按[第 52 阶段](docs/stage-52.md)复核源位置、类型身份、展开预算、缓存和实际端口。用 `cargo test --locked --test named_data --test pure_functions --test static_generate --test native_interfaces --test native_system` 短测。块 RAM 的主验证目标为 [HX1K-TQ144](docs/stage-52ram.md)。分别报告模型是否能执行、[原始引脚冷启动](docs/stage-52cold.md)、位流回放和[时序覆盖](docs/stage-52coverage.md)。

Rust 默认启用[局部类型、定宽位操作与全积](docs/syntax.md)。使用[标准库索引](stdlib/README.md)查找组件，与用户库共用显式导入规则。模板、记录、枚举译码与协议监测在[配套工具](docs/stage-51.md#按工程问题查能力)层实现，生成或检查普通 XDL。变更时按实际层次保留原始输入、来源和端点。

Rust 支持[多时钟层次、事件桥和异步 FIFO](docs/stage-8c.md)、[同钟父子直接异步复位](docs/stage-n1b1.md)、进程内增量构建、双格式 RTL、两级 RTLIL 直出、解释执行与 L0 主钟、接口预算检查。可选 [LLVM ORC](docs/stage-7d3.md) 在进程内编译隐式沿二态重放。多时钟仿真使用显式事件。Rust 支持[同域 RAM、ROM 与同步 FIFO](docs/storage.md#rust-存储与镜像)。Python 原型保留独立对照、跨域通道和二态本机仿真实验。按任务选读相关文档。

| 要做的事 | 从这里开始 |
| --- | --- |
| 推进 Rust 工具链或验收迁移 | 查[分阶段计划](docs/roadmap.md)和[首版验收单](docs/stage-5.md)。直接验证本次候选二进制的产物，Python 参考结果单列 |
| 推进多文件工程或优化调度 | 查[实施顺序](docs/roadmap.md#实施顺序与依赖)、[跨实例接线规则](docs/syntax.md#rust-跨实例接线)和[工程验收](docs/roadmap-review.md#工程验收条件)。区分端口双向依赖和实际组合环，保持原有握手延迟与逐实例状态 |
| 复刻开源硬件或做系统联调 | 按[系统验收条件](docs/roadmap.md#首个可用版本的系统验收)查 [RISC-V SoC](docs/rv32-plan.md)和 [TPU 与卷积](docs/npu-plan.md)。先固定上游修订、许可、配置、输入和独立判据。按指令提交、协议事件或逐拍结果分别核对，区分上游行为与 XDL 扩展 |
| 扩展工程规模或测试容量 | 按[五档规模计划](docs/scale-plan.md)分别记录展开实例、共享定义和状态。每条路径单列最大通过规模、首个失败与未执行项，受控拒绝只计入保护测试 |
| 编写新例或复查三种语法 | 默认使用 [next 草案](docs/syntax.md)，参考[逐电路结果](docs/syntax-results.md)和[验收标准](docs/syntax-plan.md) |
| 涉及边沿、锁存、使能、复位或跨域 | 按[时钟设计](docs/clocking.md)核对触发事件，使用[时钟样例](examples/clocks/level.xdl) |
| 修改存储器、队列或跨域协议 | 查[存储与跨域验收](docs/storage.md)。核对沿前交付、沿后状态、复位期间的在途项和实际综合端口 |
| 编写时序约束、对接 STA | 按[时序设计](docs/timing.md)将 `@period(…)`、`timing` 和 `.xdlt` 归入同一 Timing IR。保留裸 `@域名`，不从注释读取约束。按[目标能力](docs/target-extensions.md)核对覆盖，缺少检查不能判定通过 |
| 添加厂商原语或项目 IP | 查[原语包与模型边界](docs/primitives.md)。新增器件不能在核心分支硬编码，核对控制优先级、模拟视图和实际引脚 |
| 修改硬件节点、图校验、RTL 或 JSON 输出 | 查[硬件 IR 与阶段验收](docs/ir.md)、[双 RTL 映射](docs/stage-rtl-map.md)和[四种输出对照](docs/stage-8a.md)。前端保留类型、原始名称和源位置，各目标的名称转义放在输出器中 |
| 修改签名、约束、实例化或增量编译 | 查 [7a 实现与边界](docs/stage-7a.md)和[模块规则](docs/modules.md)。对照同一输入下的热构建与干净构建，核对 RTL、IR、诊断和失效范围 |
| 从外部项目引入特性 | 先查[调研和设计取舍](docs/studies/README.md)里的来源、已知失效条件和验收用例 |
| 把工程问题反馈给 XDL | 按[跨领域验证](docs/circuit-validation.md)选取对照，按[语言反馈清单](docs/language-feedback.md)补最小复现、判错方法和下一次决定的阶段。结论回链报告与提交 |
| 设计参数、类型、接口、时序或诊断 | [HDL 特性、历史问题与反例](docs/hdl-lessons.md)、[相近项目与已知风险](docs/related-projects.md) |
| 选择 IR、实现后端、设计性能实验 | [无 Scala 的编译与仿真方案](docs/compiler-evaluation.md) |
| 改进代理协作、测试分层或评估 AI 修复效率 | [五个项目的工程实践](docs/ai-engineering.md) |

从仓库根运行 `git status -sb` 确认工作区，在已有修改上继续，避免覆盖他人的工作。语法原型用 Python 3.10+ 标准库，检查命令从根目录运行。

- [7d.1 基准](experiments/stage7d/README.md)用 `python3 -m unittest discover -s experiments/stage7d -t .` 检查合同，用 `python3 -m experiments.stage7d.summary docs/measurements/stage-7d1` 核对正式样本。[扩充集](docs/pre-7d2.md)另用 `python3 -m experiments.stage7d.summary --suite extended docs/measurements/pre-7d2`。原六组内核配对复测用 `python3 -m experiments.stage7d.paired --baseline "$old_probe" --candidate "$new_probe" --csv target/paired.csv`，两份无插桩程序的构建见[复测命令](experiments/stage7d/README.md#配对复测)。新测量另需 Linux、GNU time、Icarus 及 VPI 头文件、Verilator 和 C/C++ 工具链。`profile-replay` 特性仅用于分段和分配统计，内核吞吐用无插桩构建。
- [7d.2a 交互和批量](docs/stage-7d2a.md)用 `cargo test --locked --test batch_cli` 检查持续输入与分批边界。逐条请求用默认模式，长轨迹按需选 `--batch-size 256`。显式事件对照用 `python3 -m experiments.stage6b.check_extra --compiler target/release/xdl --batch-size 7`。用 `python3 -m experiments.stage7d.summary_2a docs/measurements/stage-7d2a` 核对全表。新测量按[复现命令](experiments/stage7d/README.md#7d2a-交互与批量输出)运行，配对编辑的版本先后与冷热顺序要交叉平衡。
- [7d.2b 采样与分配](docs/stage-7d2b.md)用 `cargo test --locked --test output_slots --test sim_cli --test batch_cli` 检查槽位、首错和传输。采样按声明顺序，JSON 键按字典序。`step_into` 返回 `false` 时不得使用沿前槽。用 `python3 -m experiments.stage7d.sampling --summary docs/measurements/stage-7d2b/sampling.csv` 核对十组结果。新测量按[复现命令](experiments/stage7d/README.md#7d2b-采样与分配)分开统计内核、采样和完整进程峰值。
- [7d.2c 定宽运算](docs/stage-7d2c.md)用 `cargo test --locked --test fixed_width` 检查位宽、进位和未知位。全图选宽必须包含中间节点。构建 release 后用 `python3 -m experiments.stage7d.widths --compiler target/release/xdl` 交叉检查单步、显式事件和双 RTL，需 Icarus。用 `python3 -m experiments.stage7d.summary_2c docs/measurements/stage-7d2c` 核对运算路径和复测，见[复现命令](experiments/stage7d/README.md#7d2c-定宽运算)。
- [7d.2d 执行计划](docs/stage-7d2d.md)用 `cargo test --locked --test plan_semantics --test shared_plan --test plan_workloads` 检查旧值、状态隔离和依赖失效。只复用不可变计划，错误按当前导出名生成。用 `python3 -m experiments.stage7d.summary_2d docs/measurements/stage-7d2d` 核对建模、执行和布局对照，见[复现命令](experiments/stage7d/README.md#7d2d-执行计划)。
- [7d.2e 常驻编辑](docs/stage-7d2e.md)用 `target/release/xdl --session-v1`，每行传完整清单，重放从初态开始。`capture` 会嵌入源码和激励，错误包只在明确请求时生成。用 `cargo test --locked --test session_v1 --test error_context --test replay_bundle` 和 `python3 -m experiments.stage7d.check_bundles --compiler target/release/xdl` 核对协议和空目录重放。用 `python3 -m experiments.stage7d.summary_2e docs/measurements/stage-7d2e` 复核长会话，[采集](experiments/stage7d/README.md#7d2e-常驻编辑与重放)需 Linux。
- [7d.2f 综合验收](docs/stage-7d2f.md)用 `python3 -m experiments.stage7d.summary_2f docs/measurements/stage-7d2f` 核对十组输入、程序摘要和逐项结论。用 `python3 -m experiments.stage7d.check_formats --baseline "$old/xdl" --compiler "$new/xdl"` 对照双 RTL、签名和约束，需 Icarus、VPI 头和 C 编译器。用 `python3 -m experiments.stage7d.check_session --compiler "$new/xdl"` 查整条轨迹及末行故障恢复。二进制构建、完整反馈和重链接复测见[复现命令](experiments/stage7d/README.md#7d2f-综合取舍)。
- [7d.3 进程内 ORC](docs/stage-7d3.md)在 Linux x86-64 上使用 LLVM 21 共享库和 `llvm-config`。运行 `cargo test --locked --all-targets --features llvm-orc`，另验默认构建。`--sim` 加 `--engine orc` 或 V1 请求加 `"engine":"orc"`，超出子集必须明确报错。按[复现命令](experiments/stage7d/README.md#7d3-进程内-orc)准备两版后用 `python3 -m experiments.stage7d.check_orc --compiler target/stage7d3/jit/xdl --standalone target/stage7d3/static/xdl`。用 `python3 -m experiments.stage7d.summary_3 docs/measurements/stage-7d3` 离线核验。
- [7d.4 引擎选择](docs/stage-7d4.md)用 `python3 -m experiments.stage7d.summary_4 docs/measurements/stage-7d4 --full` 复核，测试用 `python3 -m unittest discover -s experiments/stage7d -t .`。按[测量合同](experiments/stage7d/ENGINE.md)构建后，用 `python3 -m experiments.stage7d.engine_errors --compiler target/stage7d4/jit/xdl --standalone target/stage7d4/static/xdl --json target/stage7d4/errors.json` 查跨批首错和显式重试。新进程、常驻换输入和已打包输入的收益分别判断。
- [最小工程清单](experiments/project_manifest/README.md)用 Python 3.11+ 运行 `python3 -m experiments.project_manifest experiments/hierarchy_probe/rig/xdl.toml --compiler target/release/xdl`。单测用 `python3 -m unittest discover -s experiments/project_manifest -t .`。
- [R0](experiments/rv32/README.md) 用 `python3 -m experiments.rv32 --pico "$PICO"`，需固定版 PicoRV32、LLVM 工具链、Sail 和 Icarus。[N0](experiments/tiny_tpu/README.md) 用 `python -m experiments.tiny_tpu "$TINY_TPU"`，需固定 tiny-tpu 修订、Verilator、cocotb 和独立 Python 环境。参考环境通过不能替代 XDL 实现验收。
- [R2 多周期核](experiments/rv32/core/README.md)用 `python3 -m unittest discover -s experiments/rv32 -t .` 和 `python3 -m experiments.rv32.core --compiler target/release/xdl` 检查提交、访存和双 RTL 及网表，需 Linux、Icarus 和 Yosys。加 `--orc "$jit" --swaps` 核对显式 ORC 和常驻会话换程序。外部参考与 ELF 复测见[运行命令](experiments/rv32/core/README.md#复测入口)。
- [双 RTL 输出映射](docs/stage-rtl-map.md)用 `cargo test --locked --test rtl_map --test map_cli` 和 `python3 -m experiments.rtl_map --compiler target/release/xdl --json target/rtl-map.json`，需 Python 3.10+、Icarus 和 Yosys。用 `--emit map` 导出，`--verify-map` 只核对映射，检查已有文件另加 `--verify-sv`、`--verify-v`。复测[展开限额](docs/scale-baseline.md)用 `cargo test --locked --release --test expansion_limits -- --include-ignored --test-threads=1`。
- [R4a AXI4-Lite](docs/stage-r4a.md) 短测用 `target/release/xdl examples/axi_lite/AxiLoop.xdl --lib examples/axi_lite/AxiBridge.xdl --lib examples/axi_lite/AxiDevice.xdl --sim examples/axi_lite/short.jsonl`。运行 `python3 -m unittest discover -s experiments/axi_lite -t .` 和 `python3 -m experiments.axi_lite --compiler target/release/xdl`，需 Linux、Python 3.10+、Icarus 和 Yosys。完整回归按[复测入口](experiments/axi_lite/README.md#从仓库根复测)加 `--orc`。分开核对 VALID 首次有效、实际握手、响应和副作用。
- [R4b 参数化互连](docs/stage-r4b.md)短测用 `python3 -m experiments.interconnect --compiler target/release/xdl --quick`，单测用 `python3 -m unittest discover -s experiments/interconnect -t .`。需 Python 3.10+。完整回归去掉 `--quick`，另需 Icarus 和 Yosys。双引擎、S 档和连续编辑见[复测入口](experiments/interconnect/README.md#从仓库根复测)。改接口时复查[等宽错接和相邻端点](docs/rv32-plan.md#接口设计反馈)。
- [R4c 轮询 MCU](docs/stage-r4c.md)单测用 `python3 -m unittest discover -s experiments/mcu -t .`，先构建 release 以运行接线和窄读测试。仅测桥用 `python3 -m experiments.mcu --compiler target/release/xdl --quick --only bridge`。去掉 `--only bridge` 运行基本固件，另需 Clang、LLD 和 LLVM 二进制工具。双 RTL、综合网表、双引擎与百实例编辑见[复测入口](experiments/mcu/README.md#从仓库根复测)。改 MMIO 时核对地址迁移、读清零、写一清零、复位与端点身份。
- [R6a.1 机器态](docs/stage-r6a1.md)单测用 `python3 -m unittest discover -s experiments/machine -t .`。核短测用 `python3 -m experiments.machine --compiler target/release/xdl --quick --only local`。去掉 `--only local` 运行陷阱固件，另需 Clang、LLD 和 LLVM 二进制工具。核对异常时分别检查原始地址、总线请求、陷入状态和返回首条指令。修改处理器时保留旧核回归，双 RTL、双引擎与配置切换见[复测入口](experiments/machine/README.md#从仓库根复测)。
- [R6a.2 机器中断](docs/stage-r6a2.md)短测用 `python3 -m experiments.interrupts --compiler target/release/xdl --quick --only local`。整机去掉 `--only local`，需 LLVM 工具。改中断或 CSR 时复查在途访问、同拍再触发、窄读副作用和恢复 PC。见[配对固件与配置切换](experiments/interrupts/README.md#从仓库根复测)和[M 档集中器](experiments/irq_scale/README.md#从仓库根复测)，两组分开计数。
- [R5 同核换总线](docs/stage-r5.md)构建 release 后用 `python3 -m experiments.r5.paired --quick` 交互重放六组固件。单测用 `python3 -m unittest discover -s experiments/r5 -t .`。改主机或目标时另跑[独立激励、硬件和切回](docs/stage-r5.md#从仓库根复测)。区分地址接受、设备副作用、应答和指令提交。跨延迟对照保留轮询和读清结果。
- [R6b 两级核](docs/stage-r6b.md)用 `python3 -m unittest discover -s experiments/r6b -t .` 复核离线证据。构建 release 后用 `python3 -m experiments.r6b.traps --quick` 查中断与迟到应答同沿，`python3 -m experiments.r6b --quick` 交互重放六组整机。改停顿、取消和预取时按[复测入口](docs/stage-r6b.md#从仓库根复测)补长等待与四路硬件。分开统计真实接受、作废排空和有效交付，记录前提未触发的检查。
- [N4a 轮询加速器](docs/stage-n4a.md)用 `python3 -m experiments.n4a --quick` 校验双任务、UART 和全量扫描。去掉 `--quick` 后另验三个故障。单测用 `python3 -m unittest discover -s experiments/n4a -t .`。先构建默认 release，LLVM 固件与硬件回放见[复测说明](experiments/n4a/README.md)。
- [N4b 共享存储与 DMA](docs/stage-n4b.md)用 `python3 -m experiments.n4b --quick --profile poll` 和 `python3 -m experiments.n4b.cache --quick`，另跑 `python3 -m unittest discover -s experiments/n4b -t .`。区分最后存储写入、写响应、成功完成、确认和缓存交接。大规模回放分开标记[原生展开与逐套验证](docs/stage-n4b-scale.md)。
- [N5 上游卷积](docs/stage-n5.md)用 `python3 -m unittest discover -s experiments/n5 -t .` 离线核对。重建按[固定修订和依赖](experiments/n5/README.md)执行，原始失败配置、上游通过配置和 XDL 替换配置都要保留。核对实际部分和与完整输出，不能只查 CRC。
- [8c 多时钟](docs/stage-8c.md)用 `python3 -m experiments.stage8c --compiler target/release/xdl --quick`。四路回放需 Icarus 与 Yosys，另测 `cargo test --locked --test multiclock_hierarchy --test channel_sim --test channel_output`。另用 `python3 -m experiments.stage8c.memory --compiler target/release/xdl` 对照同沿写保护与组合 ROM。保留停钟、同时沿和两域分别释放。
- [9a 目标包](docs/stage-9a.md)用 `python3 -m experiments.stage9a --compiler target/release/xdl`，需 Python 3.11+ 与 OpenSTA 2.0.17。仅对可信包运行 Tcl。[9b 原语](docs/stage-9b.md)用 `python3 -m experiments.stage9b --ice40 /usr/share/yosys/ice40/cells_sim.v`，需 Icarus、Yosys、OpenSTA。参照实物引脚模型复测控制优先级。
- [10 时序](docs/stage-10.md)用 `python3 -m experiments.stage10 --libs "$libs" --compare`，需指定三角 Liberty、Yosys、ABC、Icarus 和 OpenSTA。XDC 另跑 `python3 -m experiments.stage10.xdc --compare`。核对覆盖缺失、工具诊断和实际裕量。[11 FPGA 布线](docs/stage-11.md)用 `python3 -m experiments.stage11 --check` 离线检查，实跑另需 nextpnr-ice40 与 IceStorm。
- [工程时序与器件扩展](docs/timing.md#现在能验证什么)用 `python3 -m unittest discover -s experiments/constraints -t .` 和 `python3 -m experiments.targets7 --check` 复核。真实网表用 `python3 -m experiments.stage10.paths --libs "$libs" --compare`。P0～P2 的命令各见实测表，保留漏项、误切、违例、库和模式错配，不将外部探针计作语言支持。
- [R7 缓存](docs/stage-r7.md)用 `python3 -m experiments.r7.run --quick`，单测用 `python3 -m unittest discover -s experiments/r7 -t .`。另测 `python3 -m experiments.r7.hardware.system --jobs 4`，需 Icarus、Yosys、GNU time。核对写回、失效、MMIO 旁路、错误和 DMA 交接。
- [R8 双域整机](docs/stage-r8.md)用 `python3 -m experiments.r8 --compiler target/release/xdl`。另建 ORC 可加 `--orc "$jit" --verify`。离线用 `python3 -m unittest discover -s experiments/r8 -t .` 和 `python3 -m experiments.r8.board --check`。分别报告[四路硬件](experiments/r8/hardware/README.md)、[布线与管脚](docs/stage-r8-board.md)和[器件数字模型证据](docs/stage-34.md#没有板卡时怎样验证)。
- [R6c 的 DMA 与共享 RAM](experiments/r6c/README.md)用 `python3 -m unittest discover -s experiments/r6c -t .` 复核，构建 release 后用 `python3 -m experiments.r6c --quick` 跑六组固件。改并发或仲裁时另跑 `python3 -m experiments.r6c.concurrent --quick` 与 `python3 -m experiments.r6c.shared --quick`。核对实际落地和响应归属，按每个主机分别统计竞争获准与受阻，保留整机未触发的定向反例。
- [第二轮候选](docs/stage-round2.md)用 `python3 -m unittest discover -s experiments/round2 -t .` 离线检查。F15 补丁无法直接应用于 8c 之后的源码。请在历史修订复测，[完整对照](experiments/round2/README.md)要区分正式和试验版 ORC，保留已知差异和漏检。
- [第三轮迁移](docs/stage-round3.md)与[第四轮修改](docs/stage-round4.md)分别用 `python3 -m unittest discover -s experiments/round3 -t .` 和 `python3 -m unittest discover -s experiments/round4 -t .`。先建默认 release，保留完整 Git 历史，用 `python3 -m experiments.round4.build` 在临时目录构建原版 F15，再用 `python3 -m experiments.round4` 及 `python3 -m experiments.round4.repair.score --verify` 复核。保留首次迁移失败，重放和独立作答分别计数。
- [N3 分块卷积](docs/stage-n3.md)构建 release 后，用 `python3 -m experiments.tiny_tpu.sync --quick` 对照复位，`python3 -m experiments.conv --quick` 重放一层，另用 `python3 -m experiments.window --quick` 和 `python3 -m experiments.rle_fifo --quick` 检查流控。全量与[故障矩阵](experiments/conv/README.md#完整验证)需 Icarus 和 Yosys。区分完成脉冲、末项落入寄存器和握手交付。
- [8b.2～8b.4 原生存储](docs/stage-8b.md)构建 release 后，用 `python3 -m experiments.stage8b.simulation --quick` 对照逐位事件，用 `python3 -m experiments.stage8b.hardware --quick` 检查四种输出综合前后，另需 Icarus 和 Yosys。全量去掉 `--quick`。整机用 `python3 -m experiments.stage8b.system --only r4c/basic` 短测，`python3 -m experiments.stage8b.system.report --hardware docs/measurements/storage-system-hw.json` 交叉检查两份归档。全已知轨迹成本用 `cargo build --release --locked --example storage_cost` 和 `target/release/examples/storage_cost`，见[测量说明](experiments/stage8b/cost/README.md)。区分无镜像与全零镜像，不能将 ORC 拒绝记为仿真通过。
- [8b.1 存储端口](docs/stage-8b.md)用 `python3 -m experiments.stage8b` 导出向量并显式运行两项默认跳过的 Rust 集成测试。`--full` 另用 Icarus 重放 Python 双 RTL 并用 LLVM 工具链重建固件。区别端口重放与编译后的整机运行。
- [第一轮候选](docs/stage-round1.md)用 `python3 -m experiments.round1 --quick` 复测。完整对照需默认 release、另建的 ORC、Icarus、Yosys 和固件工具，逐项保留原写法与综合成本。
- [五组补充工程](docs/circuit-validation.md#五组补充工程)可用 `python3 -m unittest discover -s experiments/fft -t .` 分别替换为 `sortnet`、`video`、`mac_frames` 和 `noc` 复核。四路回放见各工程 README。按独立故障数和输入数统计，保留同宽错接、停顿恢复和首差相位。
- [DSP 与变长输出](experiments/baselines/README.md)用 `python3 -m unittest discover -s experiments/baselines -t .` 验证参考和判错，`python3 -m experiments.baselines.summary` 复核归档。执行 `python3 -m experiments.baselines fir --compiler target/release/xdl --quick` 短测，另可选 `cordic`、`fixed`、`rle`。全量另验 ORC 和四种输出综合前后。
- [N2 完整计算顶层](docs/stage-n2.md)构建 release 后用 `python3 -m experiments.tiny_tpu.full --compiler target/release/xdl --quick` 重放首块。用 `--local` 代替 `--quick` 核对四个部件、顶层和五个故障，需 Python 3.10+、Icarus 和 Yosys。按[全部对照](experiments/tiny_tpu/full/README.md#全部对照)用固定版上游和 Verilator 逐事件检查调试口与结果。
- [N1b.2 处理单元与相邻两级](docs/stage-n1b2.md)用 Python 3.10+ 跑 `python3 -m unittest discover -s experiments/tiny_tpu -t .`。构建 release 后用 `target/release/xdl examples/tiny_tpu/Pe.xdl --lib examples/mac/Mul8.xdl --events examples/tiny_tpu/short.jsonl` 短测。按[完整对照](experiments/tiny_tpu/pe/README.md#完整对照)核对上游、横向激活、纵向部分和及四种输出，另需固定修订的 tiny-tpu、Git、GNU Make、C++、Verilator、Icarus 和 Yosys。
- [N1b.1 同钟父子异步复位](docs/stage-n1b1.md)用 `cargo test --locked --test async_hierarchy --test project_binding` 检查接线与诊断。构建 release 后用 `target/release/xdl examples/async_hierarchy/Pipeline.xdl --lib examples/async_hierarchy/Stage.xdl --events examples/async_hierarchy/short.jsonl` 短测。四种输出用 `python3 -m experiments.async_hierarchy --compiler target/release/xdl`，需 Python 3.10+、Icarus 和 Yosys。按[复测入口](experiments/async_hierarchy/README.md#从仓库根复测)检查错拍、漏复位与编辑恢复。
- [8a 网表](docs/stage-8a.md)用 `cargo test --locked --test direct_netlists --test map_cli` 和 `python3 -m experiments.stage8a.small --compiler target/release/xdl --quick` 短测，另需 Yosys 与 Icarus。修改输出时用 `--emit netmap` 核对四格式，按[影响范围](experiments/stage8a/README.md#从仓库根复测)补等价、时钟、跨层追溯、整机或集中器重放。区分原始单元、综合重编码和器件结果。
- [R3 基础指令](experiments/rv32/isa/README.md)用 `python3 -m experiments.rv32.isa --compiler target/release/xdl --local`，需 Linux、Python、Icarus、Yosys、Clang、LLD 和 LLVM 二进制工具。完整验收将 `--local` 换成 `--pico "$PICO" --orc "$jit"` 并准备 R0 的 Sail。分开记录正常提交与环境停止，寄存器写入还要通过后续读取验证。
- [多文件与接线审查](docs/roadmap-review.md)用 `python3 -m experiments.hierarchy_probe.rig --compiler target/release/xdl` 和 `python3 -m experiments.hierarchy_probe.pipe --compiler target/release/xdl`，需 Icarus、Yosys。两种顺序均须通过，查环和冷热恢复均须命中。大扇出检查用 `python3 -m experiments.hierarchy_probe.fanout --compiler target/release/xdl`，需 Linux 和 GNU time。
- [双源仲裁](experiments/round_robin/README.md)、[R1 部件](experiments/rv32/parts/README.md)、[本地端点](experiments/local_bus/README.md)和 [N1a 乘加](experiments/mac/README.md)可先用 `python3 -m experiments.round_robin --compiler target/release/xdl` 验收仲裁，再替换模块名为 `experiments.rv32.parts`、`experiments.local_bus`、`experiments.mac` 可逐项核对。需 Icarus 和 Yosys。完整命令见[前置验收](docs/pre-7d2.md#复现)。
- [7c 队列与 UART](docs/stage-7c.md)短测用 `target/release/xdl examples/uart/UartTx.xdl --lib examples/fifo2/next.xdl --sim examples/uart/short.jsonl`。完整验收用 `python3 -m experiments.stage7c --compiler target/release/xdl`，需 Icarus 和 Yosys。单测用 `python3 -m unittest discover -s experiments/stage7c -t .`。
- UART 进程内测量用 `cargo run --locked --release --example measure_uart`，端到端冒烟用 `python3 -m experiments.stage7c.measure --compiler target/release/xdl --rounds 1 --bursts 1 --csv target/uart-smoke.csv`，需 GNU time。正式对照按[复现命令](docs/stage-7c.md#复现命令)固定源例、握手、两侧观察点和故障位置，单列传输与外部校验开销。
- [7b 约束随实例绑定](docs/stage-7b.md)在下方 Pair 层次命令后加 `--timing examples/timing/Pair.xdlt --timing examples/timing/wide.xdlt --emit timing`。在会话中请求 `{"emit":"timing"}`，只改外置预算须重查时序并复用硬件，失败请求不得污染上次成功快照。
- 7b 验收用 `python3 -m experiments.stage7b --compiler target/release/xdl`，单测用 `python3 -m unittest discover -s experiments/stage7b -t .`。进程内测量用 `cargo run --locked --release --example measure_timing`，端到端冒烟用 `python3 -m experiments.stage7b.latency --compiler target/release/xdl --rounds 2 --csv target/latency.csv`。静态版和峰值见[复现命令](docs/stage-7b.md#复现命令)。
- [7a 层次编译](docs/stage-7a.md)用 `target/release/xdl examples/hierarchy/Pair.xdl --lib examples/hierarchy/Lane.xdl --lib examples/counter/next.xdl`，加 `--session` 启动逐行 JSON 会话。加 `--emit signature` 看顶层接口，或 `--emit ir` 查项目图。无 `--lib` 的单模块 IR 保持原格式。
- 层次验收用 `python3 -m experiments.stage7a --compiler target/release/xdl`，需 Icarus 和 Yosys。验收单测用 `python3 -m unittest discover -s experiments/stage7a -t .`。构建计时用 `cargo run --locked --release --example measure_project`，Linux 下加 `-- --peaks` 记录峰值。跨版本 Fifo2 复测用 [stage7a.recheck](docs/stage-7a.md#复现命令)，另需 GNU time。
- [6c 主钟](docs/stage-6c.md)用 `target/release/xdl examples/timing/Blink.xdl --timing examples/timing/board50.xdlt --emit timing`。用 `python3 -m experiments.stage6c --compiler target/release/xdl` 验收，单测用 `python3 -m unittest discover -s experiments/stage6c -t .`。检查未约束端口和 `sta: not_run`，L0 通过不能说明时序收敛。
- 复测约束代价用 `python3 -m experiments.stage6c.measure --compiler target/release/xdl --rounds 1 --csv target/blink.csv` 冒烟。跨版本的 `compare`、`recheck`、`counter` 命令及两份静态版的构建见[复现测量](docs/stage-6c.md#复现测量)，完整对照需 Linux x86-64、GNU time、Icarus 和 LLVM。
- [6b 事件与复位](docs/stage-6b.md)用 `target/release/xdl examples/clocks/level.xdl --events examples/clocks/level.jsonl`。双 RTL 和解释器交叉验收用 `python3 -m experiments.stage6b --compiler target/release/xdl`，需 Icarus、Yosys。显式时钟扩充集用 `python3 -m experiments.stage6b.check_extra --compiler target/release/xdl`，单测用 `python3 -m unittest discover -s experiments/stage6b -t .`。未知输出要核对 `null`，双沿同写默认拒绝导出。
- [6b 外置 ORC 实验](experiments/orc/README.md)用 `python3 -m experiments.orc --compiler target/release/xdl`，需 Linux x86-64、带共享库的 LLVM 和 `llvm-config`，实测 21.1.8。单测用 `python3 -m unittest discover -s experiments/orc -t .`。[三路径计时](experiments/orc/MEASURE.md)用 `python3 -m experiments.orc.measure --compiler target/release/xdl --csv target/replay.csv`，另需 Icarus 和 GNU time。
- [6a 单模块短测](docs/stage-6a.md)用 `target/release/xdl examples/blink/next.xdl -P CLK_HZ=18 -P BLINK_HZ=3 --sim examples/blink/short.jsonl`。外部核对用 `python3 -m experiments.stage6a --compiler target/release/xdl`，验收单测用 `python3 -m unittest discover -s experiments/stage6a -t .`。
- 第五阶段验收用 `python3 -m experiments.stage5 --compiler 路径 --json 结果.json`，显式 Python 对照用 `--reference` 替代 `--compiler 路径`。需 Icarus、Yosys 和 Git。验收程序单测用 `python3 -m unittest discover -s experiments/stage5 -t .`。
- 生成 RTL 用 `python3 -m experiments.syntax examples/blink/next.xdl -P CLK_HZ=12 -P BLINK_HZ=2`，默认输出到终端，可加 `-o 文件.sv`。
- `--emit sv` 和旧选项 `--emit rtl` 都生成 SystemVerilog。`--emit v` 生成 Verilog-2001。`--emit rtlil` 保留字级单元，`--emit gates` 直接生成单比特通用门网表，二者都用 `.il` 保存。扩展名不决定目标。
- 查看图用 `python3 -m experiments.syntax examples/adder/next.xdl -P W=65 --emit ir`。对照迁移前的 RTL 和耗时用 `python3 -m experiments.syntax.compare_ir "$baseline"`，该命令会运行[从 2a5d33c40f83 导出的基线代码](docs/ir.md#复现与开销)。
- Python 三层对照用 `python3 -m experiments.syntax examples/hierarchy/Pair.xdl --lib examples/hierarchy/Lane.xdl --lib examples/counter/next.xdl`。加 `--emit signature` 查接口。多次编辑用[增量会话](docs/modules.md#连续编辑时怎么使用)。
- Python 实例隔离用 `python3 -m experiments.syntax.check_instances`，需要 Icarus 和 Yosys。测冷暖构建用 `python3 -m experiments.syntax.measure_project`，只需 Python。
- 单元测试用 `python3 -m unittest discover -s experiments/syntax -t .`。扩充三种语法的共同电路时，同时核对[向量清单](experiments/syntax/suite.py)和[独立参数清单](experiments/syntax/test_evidence.py)。测量规模与编译时间用 `python3 -m experiments.syntax.measure`。
- 外部回归用 `python3 -m experiments.syntax.check next clocked step`，分频边界专项用 `python3 -m experiments.syntax.verify_rtl next clocked step`。这两项需要 PATH 中有 `iverilog`、`vvp`、`yosys`。
- RAM、同步队列与跨域通道分别用 `python3 -m experiments.syntax.check_ram`、`python3 -m experiments.syntax.check_fifo`、`python3 -m experiments.syntax.check_channels`。映射后重放同组激励用 `python3 -m experiments.syntax.check_storage_netlists`。均需 Icarus 和 Yosys。
- [第四阶段](docs/compiler-evaluation.md#第四阶段输出规划)的双 RTL 回归用 `python3 -m experiments.syntax.check_formats`，字级和门级回归用 `python3 -m experiments.syntax.check_lowering`，均需 Icarus 和 Yosys。Linux 下用 `python3 -m experiments.syntax.measure_backends --rounds 1 --tops Blink` 冒烟，正式测量保留多轮原始样本。
- [本机事件仿真](docs/native.md)用 `python3 -m experiments.syntax.check_native`，对照性能用 `python3 -m experiments.syntax.measure_native`。需要 Linux、支持 C23 `_BitInt` 的 Clang 和 Icarus。
- [代理首稿重放](docs/agent-trials.md)用 `python3 -m experiments.agent_trials --target sv`，需要 Icarus。评分器单测用 `python3 -m unittest experiments.agent_trials.test_trials`。保留首稿与反馈后的答案，模型作答次数和工具重放次数分开统计。
- [原语绑定反例](experiments/primitive_probe/README.md)用 `sh experiments/primitive_probe/check.sh /usr/share/yosys/ice40/cells_sim.v`，需 Icarus 与 Yosys 0.52 对应的模型文件。
- [STA 覆盖反例](experiments/sta_probe/README.md)用 `python3 experiments/sta_probe/check.py`，需 PATH 中的 OpenSTA 2.0.17。夹具使用虚构延迟，只验证漏检机制。[SG13G2 三角对照](experiments/sta_probe/ihp/README.md)另用 `python3 experiments/sta_probe/ihp/check.py 库目录`，需要指定修订的三份 Liberty。
- 时钟专项用 `python3 -m experiments.syntax.check_edges` 和 `python3 -m experiments.syntax.check_clocks`，依赖同上。保留同一状态双沿更新时默认拒绝综合的负例，行为仿真输出需显式传 `--sim-rtl`。
- 对照三种写法的同拍行为用 `python3 -m experiments.syntax.equivalence`，需要 Yosys。独立参考向量仍需保留。边界值、故意注入的错误和共享使能实验用 `python3 -m experiments.syntax.probes`，需要 Icarus。

独立 LLVM 实验是 `python3 experiments/llvm_bits.py`，需要 Linux、Python 3 和可链接共享库的 Clang。它只检查扩位加法和逻辑右移。新增实际构建或测试入口时，在这里补上最小可用命令和所需依赖。

## 第 12 至 18 阶段的入口

从仓库根运行。先用 `cargo build --locked --release` 构建默认 Rust 程序。配套工具用 Python 3.11+，`python3 -m xdl_tools --help` 列出可用命令。硬件对照需 Icarus、vvp 和 Yosys。只有明确要执行的本地记录才能用于进程重放。按[处理表](docs/stage-12a.md)和[结果](docs/feedback-results.md)区分工具、试用库、工程缺陷和候选语义。

| 变更范围 | 最小复测和依赖 |
| --- | --- |
| [首差追踪](docs/stage-12b.md)与[测试台命名](docs/stage-12b-bench.md) | `python3 -m experiments.stage12b --verify`，`XDL_COMPILER=target/release/xdl python3 -m unittest experiments.syntax.test_bench_names`。九路验证需 Icarus 和 Yosys。记录覆盖了哪些来源及未覆盖改动 |
| [前端](docs/stage-12c.md)与[算术](docs/stage-12c-ranges.md) | `cargo test --locked --test local_types`，另用 `--no-default-features` 验证旧语法，用 `--no-default-features --features experimental-local-types` 核对历史开关。范围检查用 `python3 -m experiments.range_checks --compiler target/release/xdl --json target/ranges.json`，含硬件对照 |
| [接线](docs/stage-12d.md)、[展开](docs/stage-12e.md)和[采样](docs/stage-12f.md) | `python3 -m experiments.stage12d --compiler target/release/xdl`，`python3 -m experiments.stage12e --quick`，`python3 -m experiments.stage12f --verify --json target/12f.json`。改硬件时给 12d 加 `--hardware`，将 12e 的 `--quick` 换成 `--check --json target/12e.json`。采样检查为 Python 库 `xdl_tools.observe` |
| [试用库](docs/stage-13.md)与[工程迁移](docs/stage-17.md) | `python3 -m experiments.stage13 --quick`，完整硬件回放去掉 `--quick`。用 `python3 -m experiments.stage17.compatibility --baseline "$old" --compiler target/release/xdl` 对照 `f3d6050` 的默认 release。历史用例沿用 `--lib`，复核原始归档见[历史选项](experiments/stage18/README.md) |
| [清单](docs/stage-14.md)与[编辑器](docs/stage-14-editor.md) | `python3 -m xdl_tools project experiments/stage14/xdl.toml --locked --compiler target/release/xdl`，`python3 -m xdl_tools editor fmt examples/blink/next.xdl`，`XDL_EDITOR_COMPILER=target/release/xdl python3 -m unittest discover -s experiments/editor -t .`。锁不符要报错，另查错误后恢复 |
| [时序](docs/stage-15.md)与[资源](docs/stage-15-resources.md) | `python3 -m xdl_tools timing examples/stage10/xdl.toml --export-only --out target/sdc` 需要空输出目录。将 `--export-only` 换成 `--liberty "$libs"` 另需 SG13G2 三角库、Yosys、ABC、OpenSTA。资源用 `python3 -m xdl_tools resources examples/storage/ram.xdl -P D=3 --synth all`，需 Yosys |
| [层次仿真](docs/stage-16.md)、[时序规模](docs/stage-16-timing.md)和[V1](docs/stage-16-session.md) | `cargo test --locked --release --test hierarchy_perf --test timing_scale --test stream_trace -- --include-ignored`，`python3 -m experiments.stage16.summary`，`python3 -m unittest discover -s experiments/timing_scale -t .`。配对测量需 Linux 和 GNU time。ORC 测试另需 LLVM 21 |
| [外部进程](docs/stage-16-process.md)和[重启](docs/stage-17-reset.md) | Linux、procfs、GNU time、硬件工具。用 `python3 -m unittest discover -s experiments/process_review -t .` 和 `python3 -m experiments.reset_review --quick --compare experiments/reset_review/results.json`。后者去掉 `--quick` 复测硬件 |
| [历史交付](docs/stage-18.md) | 在 v1.0.0 检出目录运行 `python3 -m unittest discover -s experiments/stage18 -t .`，`python3 -m experiments.stage18 --out target/xdl-trial.tar.gz`。后者从 Git HEAD 构建，需 x86-64 Linux、Python 3.12+、Cargo、readelf 和未占用的文件名 |

## 第 19 阶段的入口

[用户源码库](docs/source-libraries.md)和试用标准库共用声明与导入规则。库名、路径、模块名不得触发专用处理。保留显式 `--lib` 和不带库声明的工程。排查依赖先用 `target/release/xdl examples/imports/AudioMeter.xdl --emit sources`，再编译顶层检查实例化的模块体。

| 修改范围 | 从仓库根验证 |
| --- | --- |
| 解析、绑定、缓存及 V1 | `cargo test --locked --lib --test source_libraries --test import_session`。用 `python3 -m experiments.import_usage --compiler target/release/xdl --quick`，完整复查去掉 `--quick`，按需加 `--orc "$jit"`。检查私有访问、相邻目录、来源、未用声明与失效回切 |
| [工程](docs/import-project.md)与[编辑器](docs/import-editor.md) | `XDL_COMPILER=target/release/xdl python3 -m unittest discover -s experiments/import_project -t .`，另重跑上表编辑器、资源与时序入口。工具读取传递输入，只在可信项目中运行 |
| [RAM](docs/ram-defined.md)与[饱和](docs/narrow-fix.md) | `python3 -m experiments.ram_defined --compiler target/release/xdl` 和 `python3 -m experiments.narrow_fix --compiler target/release/xdl --orc "$jit" --json target/narrow.json`。保留首沿前、未知掩码、旧回归与新工程约定 |
| [外部仿真](docs/vvp-fault.md) | `python3 -m unittest discover -s experiments/vvp_review -t .`，`python3 -m unittest discover -s experiments/vvp_allocator -t .`。按[现场重放](docs/vvp-review.md)或[本地四态构建](docs/vvp-allocator.md)的命令另建目录。核对工具、输入、观测与故障状态，二态结果不得冲销四态失败 |
| [合并回归](experiments/stage19/README.md) | 按复测说明分别生成当前与历史报告。用 `python3 -m experiments.stage19.projects --compiler "$exe" --json "$now/projects.json"` 另查五组用户库。用 `python3 -m experiments.stage19 "$now" --default "$exe" --types "$typed" --orc "$jit" --both "$both"` 核对当前六份文件，离线检查用 `python3 -m unittest discover -s experiments/stage19 -t .` |

## 第 20 至 28 阶段的入口

默认构建后可设 `export XDL_COMPILER=target/release/xdl XDL=target/release/xdl XDL_EDITOR_COMPILER=target/release/xdl`。可选工程与验证命令用 Python 3.11+。以下的 `SUITE` 替换成对应目录名后，用 `python3 -m unittest discover -s experiments/SUITE -t .` 复查各组。完整硬件回放需 Icarus、vvp、Yosys，时序另需 OpenSTA 和模型。

| 修改范围 | 最小验证与复测范围 |
| --- | --- |
| [导入](docs/logical-libraries.md)与[选型](docs/stage-20a.md) | `cargo test --locked --lib --test logical_libraries --test logical_session --test source_libraries --test import_session`，`$XDL examples/std/MaskedPick.xdl --library std.bits=experiments/stdlib/std/bits.xdl --emit sources`。另验同名库、混合导入顺序、重绑、私有性、过期锁与来源。源码只依赖显式映射，不能用未使用的键改变实际读集 |
| [清单与增量](docs/logical-project.md)、[编辑器](docs/logical-editor.md)、[Git 源码](docs/stage-20e.md) | `python3 -m xdl_tools project experiments/logical_project/workspace/xdl.toml --compiler "$XDL" --locked`，另测 `logical_project`、`editor`、`stage20e`。Git 获取用 `python3 -m xdl_tools vendor --help` 查入口，需 Git、OpenSSL。自动测试使用隔离源，默认离线 |
| [组合](docs/stage-21.md)和[组件](docs/stage-22.md) | `python3 -m experiments.stage21 --compiler "$XDL" --hardware --logical`，`python3 -m experiments.stage22 --compiler "$XDL" --quick`。完整运行去掉 `--quick` 并给 `--orc "$jit"`。端点意图和行为预期须独立于生成器 |
| [仿真](docs/stage-23.md)与[时序容量](docs/stage-23-timing.md) | `cargo test --locked --release --test sim_expansion --test expansion_limits --test timing_preflight -- --include-ignored --test-threads=1`，`python3 -m experiments.stage23.summary`，`python3 -m experiments.stage23timing.library --compiler "$XDL"`。同时复查相邻超限、恢复、存储未知位与双时钟 |
| [多时钟](docs/stage-24.md)和[有界验证](docs/stage-25.md) | 准备 `XDL_LIBERTY` 后测 `stage24`，另测 `stage25`。用 `python3 -m xdl_tools clockpaths --help` 和 `python3 -m xdl_tools verify --help` 查看入口。核实实际路径、豁免与未决项。反例需回到相同采样相位，不外推有限步结果 |
| [大型工程](docs/roadmap.md#第-20-至-28-阶段执行顺序) | 分别测 `stage26cpu`、`stage26dsp`、`stage26npu`。另按 [R8](experiments/stage26cpu/README.md)、[信号和视频](experiments/stage26dsp/README.md)、[N5](experiments/stage26npu/README.md)复跑真实负载。比较综合必须从同等状态启动，调试导出另用进程或验证无影响。保留延迟模式和碰撞反例 |
| [编辑](docs/stage-27.md)与[交付](experiments/stage28/README.md) | `python3 -m xdl_tools assist --help`，`python3 -m experiments.stage27 --compiler "$XDL" --verify`，`python3 -m unittest discover -s experiments/stage28 -t .`。完整检查按交付说明新建报告，运行 `python3 -m experiments.stage28` 比较。离线单测不代替执行 |

## 第 29 至 34 阶段的入口

- **[工程](docs/stage-31b.md)** 使用 `python3 -m xdl_tools project examples/storage/xdl.toml --compiler "$XDL" --events --locked`。镜像在所属包声明，全量校验锁，按实际展开的存储核对网表。改动要覆盖 [29 复用](docs/stage-29.md)、[编辑器](docs/stage-31-editor.md)、[R8](docs/stage-31-r8.md)、资源、时序和[事件查询](docs/stage-32.md)。R8 与多故障回放分别用 `python3 -m experiments.stage31r8 --compiler "$XDL" --compare` 和 `python3 -m experiments.stage32 --compiler "$XDL" --verify`。
- **[综合和时序](experiments/stage30d/README.md)** 把原始结构导出与正式映射放在独立进程，比较前核对命令、起止点和工艺角。按 [FIR](docs/stage-30a.md)、[选择器](docs/stage-30b.md)与[工艺映射](docs/stage-30c.md)分别测二态、未知位、深度、面积和负裕量。
- **数字器件验收** 以具体配置的可执行模型替代实板步骤。按实际单元、模式和连接核对模型，原始工具失败与转换后的结果分别记录。缺模型或未解析黑盒不得计为通过。分别复测 [ECP5 整机](docs/stage-33a.md)和 [HX1K 位流](docs/stage-33b.md)，保留独立引脚预期与故障输入。禁止从数字功能推断电气、启动或跨域时序。
- **合并复查** 从仓库根执行 `python3 -m experiments.stage34 --jobs 6`。按 Git 跟踪的测试清单运行，跳过和失败均报未完成。工具与器件重建命令见[路线图](docs/roadmap.md#第-29-至-34-阶段执行顺序)。

## 第 35 至 38 阶段的入口

- **[时序](docs/stage-35a.md)** 用 `python3 -m experiments.stage35a --liberty "$XDL_LIBERTY" --compare`，再将首行目录传给 `python3 -m experiments.stage35a.paths "$run_dir" --compare`。同一网表按逻辑端点统计新增和消除的违例。[显式分拍](docs/stage-35b.md)另验首个有效响应、额外状态与排空。
- **[存储映射](docs/stage-36c.md)** 用 `python3 -m experiments.stage36c --compiler target/release/xdl --jobs 4` 检查四格式。按[36d](docs/stage-36d.md#复跑)将 `experimental-ram-forwarding` 与默认程序分目录构建，比较原始失败、读关闭、未初始化位、来源、实际单元和沿后路径。分别核对 [HX1K 位流](docs/stage-36a.md)与 [ECP5 初值](docs/stage-36b.md)。
- **[合并复查](docs/stage-38.md#复测入口)** 更换工具或器件模型时重跑[原语探针](docs/stage-37.md)，另用实际编译器摘要核对六份时序和器件报告。未执行的配置和额外适配单列。

## 第 39、40 阶段的入口

- **[同步读口](docs/stage-39a.md)** 默认、双 RTL 和 `experimental-rtlil-forwarding` 字级试验分别构建。字级试验用 `python3 -m experiments.stage8b.hardware --compiler target/word/release/xdl --rtlil-forwarding`。另验[四态控制](docs/stage-39four.md)、[器件与下游路径](docs/stage-39b.md)、[保留工程](docs/stage-39hold.md)和[迭代代价](docs/stage-39cost.md)。
- **[调用者](docs/stage-40b.md)** 用 `python3 -m experiments.stage40b.project --radix 8x9 --full --out target/dispatch2` 生成两拍工程，三拍改用 `--radix 8` 和新目录。分开核对可见与交付。[核心时序](docs/stage-40a.md)不能代表带反压的完整路径。
- **[联合验收](docs/stage-40.md#从仓库根复测)** 用 `python3 -m experiments.stage40.verify --help` 查看四种构建与五份报告的输入。另从干净检出运行 `python3 -m experiments.stage34 --jobs 6`。覆盖缺项保留为未测。

## 第 41 至 51 阶段的入口

- 先用 `cargo build --release --locked --bin xdl`。改[前端](docs/stage-44a.md)、[展开](docs/stage-44b.md)或[库身份](docs/stage-44c.md)跑 `cargo test --locked --test syntax_regressions --test elab_regressions --test library_regressions`。改表达式跑 `cargo test --locked --test local_types --test word_ops --test full_product`，另加 `--no-default-features` 核对旧入口。按[位操作](docs/stage-48.md)和[全积](docs/stage-50.md)复核双引擎与四种输出，单列超宽拒绝、未知位和门级预算。
- [普通模板](docs/stage-47a.md)用 `python3 -m xdl_tools expand` 做有界展开，`--check` 同查来源表和 XDL。共享声明仅留[实验复测](docs/stage-92-declarations.md)。[同宽接线](docs/stage-92-wiring.md)用 `python3 -m xdl_tools wiring check` 对独立清单复核，保留逐拍行为测试。
- 改[标准库](docs/stdlib-plan.md)用 `python3 -m xdl_tools catalog check --std` 核对全部公开签名。用 `target/release/xdl examples/std/Blend.xdl --library-root stdlib --sim examples/std/blend.jsonl` 检查[组合调用](docs/stage-92-integration.md)。旧 ProductView 随实验根 `--library-root experiments/stdlib` 复测。工具用 Python 3.11+，按[八项入口](docs/stage-51.md#按工程问题查能力)选择相应模块。例 `python3 -m unittest discover -s experiments/stage47e -t .` 核对跨文件编辑。
- 变更调用时序先核对[完整路径](docs/stage-41.md)和[交付时刻](docs/stage-41bind.md)。换目标、镜像或输出后重查[锁与实际交付物](docs/stage-42b.md)。[UP5K](docs/stage-51timing.md)用 `python3 -m experiments.stage51timing --compiler target/release/xdl --compare`，需对应模型、Icarus、Yosys 和 nextpnr-ice40。复现时序违例或缺失端点不能计作约束通过。
- 1.0.1 按[工程包构建](experiments/patchkit/BUILD.md)在两个独立目录制包，在含验收记录的主分支用 `python3 -m experiments.patch_release --verify-assets "$dist"` 复核下载件。RAM 以[HX1K 双块与双域](docs/verified-ram.md)和[HX8K 启动系统](docs/verified-system.md)的原始可执行模型为准，逐项检查映射、布线、位流恢复、注错和还原。其他器件的模型缺口不替代这两项检查。
- 历史试用包合并复测在 v1.0.0 干净 Git 副本运行 `sh experiments/stage51/rebuild.sh`，需 Linux x86-64、Python 3.12+、LLVM 21、Rust、Icarus、Yosys 等，按[重建与试用](docs/stage-51.md#重建与试用)准备环境。试用包从提交取源码，验证未提交的候选时不要把历史程序的结果算进来。[F45 修复](docs/stage-71kit.md)后传入受信修订与独立构建凭据，包内自检不能替代跨构建验证。

## 如何推进一次修改

**同一个问题在同一次工作中解决和验收。** 用问题名称组织工作，把复现、根因、修复、回归和采用决定放在同一条反馈下。分项提交以便追溯。补测或修订继续更新原记录，不再追加字母阶段、复制旧试验目录或把已能处理的缺陷转成下一轮计划。历史编号只用于追溯。确实无法验证时，说明缺少的条件和受影响的结论。

1. **把任务缩小到可验证的行为。** 给出最小输入、参数、期望输出或错误，以及判断成功的办法。修复缺陷时先复现。并行工作按独立用例或文件分工，共享接口和期望值的变更要说明依据。
2. **区分事实与提案。** 调研优先引用原始文档、版本记录或最小复现，区分设计取舍、历史缺陷、修复状态。语言提案应给出正常例、边界或错误例、硬件含义、替代写法和代价。记录采纳理由与遗留问题。
3. **找到最早的偏差。** 从真实入口追踪到解析、检查、展开、优化、输出或仿真中最先出错的阶段。在负责该行为的地方修复，保留回归用例。不要靠修改快照或放宽检查掩盖差异。
4. **用证据交接。** 说明改动、实际运行的命令与结果、未覆盖的路径和仍有风险的假设。长日志单独保留，摘要给出最小复现和首个差异。

## Git 提交规范

每次提交都使用双语消息：

- **标题**：第一行用英文，按 `type(scope): summary` 格式概括改动。
- **顺序**：标题后空一行，先列中文条目，再空一行列英文条目。两组条目顺序一致、内容一一对应。
- **正文**：用 `- ` 分条，每条只讲一个要点。先说明改了什么、为什么改，再按需列出影响和验证结果。
- **篇幅**：优先用短句。除非分条会丢失必要的上下文，否则不得使用长段落。

```text
docs(agents): require concise bullet points in commit bodies

- 中英文正文按相同顺序分条列出，方便逐项核对。
- 每条只讲一个要点，避免长段落淹没关键信息。

- Keep Chinese and English bullets in the same order for easy comparison.
- Limit each bullet to one point so key details stand out.
```

## 修改语言或工具链时

- 分清展开期常量、类型、硬件信号和有状态实例。检查参数边界、特化复用与状态隔离。让展开所读的外部输入可追踪。
- 算术变更分别检查运算结果和连接时的位宽、符号、扩展、截断及溢出。时序变更明确时钟域、复位优先级、采样时刻、延迟、未初始化值和存储器冲突行为中受影响的部分。
- 让错误能被一次定位。诊断提供稳定错误码、源区间、期望与实际值，展开错误附实例路径和关键参数。命令行失败返回非零状态，保留易解析的输出，避免只给后端栈或整段生成代码。
- 在已实现的路径上用同一输入核对独立参考结果、仿真、RTL 与网表。时序测试报告首个失配周期、信号和重放条件。文本快照用于结构检查，行为由独立预期验证。
- 维持[RTL 可读性](docs/rtl-readability.md)。两种 RTL 默认保留文件和行列来源，局部名体现受驱动对象与用途，不把源码行号写入名字。切换 `--no-source-comments` 不得改变电路。
- 两种 RTL 先分别用各自的语言模式单独解析设计文件，再加载测试台。切换格式时核对增量构建与干净构建，复用同一套独立行为预期。
- 直接门级路径无需先写出再读回 RTL。说明交付的是组合门图、含状态的通用网表，还是指定工艺库的映射结果。遇到不支持的构造应明确报出。

## 按影响范围验证

- **文档**　核对原始链接、版本、相对路径和示例。运行 `git diff --check` 与 `git diff --cached --check`，另查 `git status --short -uall` 中的新文件，这两条差异检查不覆盖未跟踪文件。
- **实现**　用本次构建先跑最小相关测试，再覆盖受影响的调用方。共享语义或 IR 改动要扩展到所有相关后端。核对实际执行的用例，分开报告通过、失败、超时、未证明、工具故障和未执行。
- **优化**　每阶段保留可复现的基线。用相同负载和检查强度交错测量，记录工具版本、环境和逐轮样本。分测冷构建、增量编辑、首条诊断、首个正确输出、纯内核吞吐、端到端耗时与峰值内存。增量结果和干净构建应一致。退化超出重复基线波动时，在当前阶段定位并记录原因。没有可比基线时只报告测量结果。

根指引只保留会改变日常操作的规则。深入调研和设计论证放入 `docs/`，反复出现且可自动判断的问题优先写成测试。

## Rust 首版

在仓库根运行 `cargo build --release --locked`，用 `target/release/xdl examples/adder/next.xdl -P W=65 --emit sv` 试编译。改 Rust 后先跑 `cargo fmt --check`、`cargo test --locked --all-targets`、`cargo clippy --locked --all-targets -- -D warnings`。按上方第五阶段入口验证本次 release 文件。再用 `python3 -m experiments.stage5.check_extra --compiler target/release/xdl` 核对全部共同电路和嵌套位宽。带 `--only` 或 `--target` 的运行属于部分检查。

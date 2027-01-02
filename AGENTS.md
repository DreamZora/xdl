# Xumi 仓库协作指南

Xumi 是一门独立的参数化硬件描述语言。**让工程师能直接读懂硬件行为，让 AI 能以低成本构造、修改、验证和优化电路。** 目标是缩短从一次编辑到拿到可信结果的时间。生成可综合 RTL、直接输出门级网表和仿真都是核心性能目标。

评审一项改动时，先问：能否更早发现错误？复杂电路是否更容易写对？功能正确时，能否看出多余的硬件和过长的路径？用实际修改、独立预期和硬件结果回答，不能用代码更短或编译更快代替。

## 根本规则

**随项目演化同步维护本指南。** 修改语言、工具、目录、验收流程或项目决策时，在同一次工作中核对并更新受影响的 `AGENTS.md` 条目、命令和链接。发现过时或冲突的指引就及时修正或删除，不得长期保留。仍有追溯价值的旧做法移至 `docs/`，注明适用修订，避免被当作当前规则。

**按源码修订确认许可。** 开发版采用 [NCRL 1.0 Draft 12](LICENSE)，范围见 [RIGHTS.md](RIGHTS.md)，不启用附约。不得把旧私有条款作为新版备选许可，也不得对普通独立产物自动附加 NCRL。交付时按[许可清单](docs/release-checklist.md#当前许可核对)核对正文、译本、声明、对应源码和第三方材料。变更许可须由权利人另行授权，不跟随上游分支自动升级；历史重建使用原修订材料。

**任何语法或特性变更都必须同步更新配套技能。** 新增、修改、弃用或移除 Xumi 语法、语言特性、标准库或工具链功能时，必须在同一次工作中更新 [Xumi 技能](.agents/skills/xumi/SKILL.md)中相关的用法、参考资料、示例和验证预期，并在合入前完成[技能复验](#修改语言或工具链时)。不得推迟到后续阶段补写。

**每轮 HDL 横向对比都必须留存 Markdown 报告。** 每次将 Xumi 与 Chisel、SpinalHDL、Veryl 等其他 HDL 比较时，须在 `docs/` 下单独保存本轮报告并提交，不覆盖历次记录。报告须注明对比日期、各语言的具体版本（含 Xumi）及本轮实际使用的 Xumi 源码提交 ID（commit ID）。若涉及多个 Xumi 修订，须逐项标明结果对应的提交，不能用报告提交或分支名代替。

**普适性优先。** 提出或评审任何语言候选时，先脱离具体应用，说明它定义了什么硬件行为、解决了什么共性问题，以及现有机制为何不足。无法独立于特定用途定义的能力不得进入语言核心。不得在语法、IR、仿真或后端为特定工程添加语义特例。

- **语言**定义跨领域共用的类型、展开、连接、时序与状态等硬件语义。当普通 Xumi、库和工具无法同等自然、安全、低成本地表达或检查共性需求时，才考虑扩展核心。能拼出相同的硬件不代表表达能力相当。
- **标准库**用公开的语言机制组合可跨领域复用的组件。参数合法性与验证覆盖分开。用 `where` 限定硬件结构或算法确实要求的关系，用可选的 [`@verified`](docs/stage-91-parameters.md) 标注验证覆盖。不得仅因缺少验证样本拒绝其他合法参数。接口必须交代位宽、时序、额外状态、资源代价和副作用。编译器不得按库名或模块名赋予特殊语义。
- **库与组件统一命名。** 仓库新建的源码库按 [标准库示例](stdlib/README.md)统一使用小写 `snake_case`，包括逻辑键各段、库声明、公开和私有组件、实现文件名与示例中的库简称。组件名不加 `X` 前缀，文件名与模块名一致。库键末段为保留字时用合法简称，如 `import common.module as cells`。这是仓库约定，不限制用户自定义库的标识符。改名时同步更新导入、索引、调用、示例和迁移说明，历史重放绑定原修订。
- **工程实现**决定具体功能、策略、结构和性能取舍。专用实现先留在工程中，领域内复用可提取为可选库，跨领域复用再按[标准库计划](docs/stdlib-plan.md)评估。生成和诊断交给工具，器件原语与时序模型交给目标包。

**把自然、安全、低成本的表达作为验收条件。** 对同一个真实修改，比较两种写法要人工同步几条规则，哪些错误可在编译或展开时提前发现，类型、形状与端点身份保留到哪里。记录修改传播到的文件与实例、AI 必须读取的上下文，以及硬件面积、路径、延迟和状态是否仍然可见。即使功能或网表相同，能消除重复维护、错接或隐性硬件代价的改进仍有价值。

**硬件语义不得受宿主机字长或后端存储布局限制。** 合法位宽在各后端保持相同语义，包括中间值、打包载荷、存储字和未知位。由工具链负责分块、运算与优化，不要求使用者拆总线、改接口或缩窄电路。资源保护按实际计算量、内存和展开规模实施，不能用固定机器字宽代替。验证跨字边界、最高有效位和进位；显式选择的引擎不得静默回退。

**分别判定实质进展、阶段完成和正式收录。** 实质进展要有可运行的新能力或实际修复，附调用入口、独立预期、反例和复跑结果。评估、设计稿和重复旧回归不能单独算作进展。只有逐项满足原定验收条件才可标记阶段完成；实现已合并、已有后续阶段或总回归通过都不能代替。未满足项回到原问题解决，不改写原合同、不拆补丁阶段。试用实现和正式收录分列。成本超出原定目标时，在原问题下修复并用相同条件对比基线，保留能拒绝旧结果的回归检查。

**历史验收只追加，不覆写。** 历史复核用[固定修订读取器](experiments/evidence.py)一起锁定验收程序、原始输入、库、扩展版本及上游报告，注明受测程序修订和工具环境。缺少原件就报错，不得改读工作树、替换旧锁、重算期望或放宽判据来消除差异。开发版必须用当前实现和实际依赖独立运行，分别记录身份差异、行为差异及首个偏差。

- 先在新目录验证；收录时放入 `experiments/<实验>/evidence/<运行标识>/`，报告用[独占创建](experiments/evidence_output.py)。修订结论另存并回链原件。不得覆盖、移动或删除原证据。
- 修改验收入口、依赖或证据前记下 `base=$(git rev-parse HEAD)`。提交前及合入前执行 [`python3 -m experiments.evidence_guard "$base"`](experiments/evidence_guard/README.md) 检查工作区、暂存区及期间的各次提交。改跨阶段读取时，另用[读取审计](experiments/evidence_audit/README.md)运行受影响的历史测试，并独立复测当前路径。

**按能力核对四轮证据。** 冻结前逐项登记保留题与判据，标明该项必须实际使用的语义、组件及失败条件。验收时对照实际源码和调用，不能用同一阶段另一项能力的通过结果补齐，也不能将冻结后才追加的题倒算为原轮次。漏项要为新候选预登记全新独立题，记录原失败。正式收录必须有可追溯的四轮证据；没有外部条件就注明影响和恢复条件。

**用正确交付衡量 AI 修改效率。** 出题前用指定构建跑通示例和允许修改区内的参考解。按[配对协议](docs/roadmap.md#如何判断-ai-修改更有效)固定公开检查和预算，保存首稿、补读及独立验收结果。把工具等待和首次正确交付分开；失败与超时计入分母。已知错稿按漏掉的具体故障复核，不能只比较检出总数。

**Xumi 的全部用户功能都必须支持脱离 Python 独立运行。** 每项功能必须有单个 `xumi` 的原生入口，覆盖编译与仿真、工程与库管理、生成、验证、差异、调试、编辑器服务、IP 接入和器件分析。不得调用 Python、`xumi_tools`、打包的解释器或脚本代理来补足功能。输入和[外部依赖](docs/architecture.md#外部依赖与构建工具)显式传入，不强制特定构建工具或包管理器。兼容旧流程、独立核验或确需外部求解、混合语言仿真时，由用户显式选择独立工具，原生驱动须能在无 Python 环境完成该路径。

**用实际功能验收独立性。** 新功能交付前、变更运行依赖或发布时，在不含 Python、`xumi_tools` 和仓库的隔离环境中执行实际命令，核对产物、诊断、失败与恢复。不能只检查 `--help` 或动态依赖。未迁移的[旧工具](docs/python-independence.md)按缺口追踪，原生替代通过前保留旧入口；不得将仅有 Python 实现的能力标为已独立。开发机可用 Python 编排试验、生成测试输入或作独立参考，不得要求用户先用它预处理工程或产生必需工件。[静态 ORC](docs/stage-7d3.md#静态单文件构建)另用 `python3 -m experiments.iteration.standalone "$jit" --static-orc` 从宿主机核对隔离程序。

**模块自包含，依赖显式。** 记录、枚举、数组、方向接口、常量和纯函数在所属模块内完整定义。显式传入载荷类型不等于导入声明；通用模块不能检查调用方的字段或数组坐标。禁止通过头文件、声明片段拼接或前置声明共享这些定义。同目录、同库或同一工程不赋予其他模块隐式可见性。普通源码库的复用单位是模块，同库可显式例化私有模块，跨库只通过公开模块及具名端口连接。保留参数化、模块内局部定义与现有模块导入。

**按变化原因决定复用。** 两处实现相似时，先分别验证“必须一起改”和“只改其中一处”。独立变化的规则允许局部重复。确实需要共同维护的电路优先封装为模块。调整边界时核对接口分组和方向、外部端口顺序、实例与状态路径、硬件成本及增量失效范围。见[第 92 阶段反向试验](docs/stage-92-sharing.md#反向试验)。

**正式与试用隔离。** 试用组件只放在 `experiments/`，用显式目录接入。默认目录、正式库清单和发行包均不得带入试用组件或依赖。参数承诺在普通 Xumi 中检查。正式器件验证采用与实际原语、端口、初始化和时钟行为对应的完整可执行数字模型，任何适配、缺项或未测路径都须另列。报告性能超线时给出受影响的用户操作、基线、实际等待、变化量、是否跨窗口复现及功能影响。

**提案必须说明归属与替代方案。** 在[反馈清单](docs/language-feedback.md)登记显式写法、故障与证据。新语义正式采纳前按[四轮验证](docs/circuit-validation.md#四轮验证与收录条件)通过最小正反例、至少两个不同领域的工程、未参与设计的保留工程以及独立 AI 修改。第四轮真人评审因没有独立参与者暂不考虑，不排期、不作为推进条件、不计入通过。保留人工可读性和可排查性目标，不从 AI 或自动回放推断人类效率。按抽象实际解决的问题区分用途，核对电路行为、硬件代价、可读性与迭代效率。证据不足时保留实验或退回库和工程，不以实例数、代码缩短或单一项目的收益代替普适性。

## 本地目录与 Git 工作区

**`target/` 只放任务结束后可整目录删除、按需重建的产物。** 目录按用途划分，以下路径相对仓库根。

| 位置 | 用途 |
| --- | --- |
| `target/` | Cargo 产物、缓存、临时 RTL、波形和可重跑的日志。并行任务分开输出，结束后清理自己创建的大型临时目录。 |
| `.tools/` | 本机复用的 EDA 工具、器件数据库、Liberty 库和[本机环境脚本](docs/stage-11.md#本机工具目录)。按工具和版本区分，通过参数或环境变量显式指定，不让编译器自动搜索。 |
| `.archives/` | 需留存的发行附件、校验表、验收原件和私有材料。按版本、源码修订和运行标识分开，禁止覆盖；重要原件另做仓库外备份。 |
| `.worktrees/` | 主工作树根下集中存放额外的开发、复测和上游检出。每个任务独占路径和构建目录。 |
| `experiments/<实验>/` | 提交实验源码、输入、复跑说明和 `evidence/<运行标识>/` 下的正式证据。本地归档不能代替入库证据。 |

前四项只在根目录由 [`.gitignore`](.gitignore) 忽略。不得用全局后缀规则隐藏实验输入和证据，也不得把本机私有文件打入发行包。干净检出所需的外部输入须有明确的准备步骤。

**额外工作树从主工作树根创建。** 先查 `git worktree list`。同仓优先用关联工作树，不在子工作树内再建工作树。只需源码时用 `git archive`。

- 开发用 `.worktrees/dev/<主题>/`，如 `git worktree add -b feat/sim-trace .worktrees/dev/sim-trace HEAD`。
- 复测用 `.worktrees/replay/<任务>-<短修订>/`，如 `git worktree add --detach .worktrees/replay/alpha1-612db20c 612db20c`。确需独立克隆的隔离验收用仓库外的新临时目录。
- [上游对照](experiments/stage102/soc/README.md)克隆到 `.worktrees/upstream/<项目>-<短修订>/` 并锁定提交。禁止在 `target/`、源码或证据目录中放 Git 检出。
- 回收前确认任务已结束，检查 `git -C "$path" status --short --untracked-files=all --ignored=matching`，保留未合入提交、改动和有用的忽略文件。关联工作树用 `git worktree remove "$path"`，不强删；独立克隆另行核对。

**忽略不等于可删。** 旧实验曾在 `target/` 保存工具和检出。运行 `cargo clean` 或清空旧目录前，先排查在用文件、嵌套 `.git`、工具和唯一副本。迁移后核对软链接、环境变量和程序内置路径，确保不再依赖旧目录。未完成保全时只清已辨明的缓存，不用 `git clean -fdx` 清扫整个仓库。

## 已确定的边界

- **同一程序，独立于厂商。** 编译和解释执行共用一个 `xumi` 可执行文件、前端和硬件 IR。普通 Xumi 的检查、解释、双 RTL 和通用网表输出无需厂商包或 EDA 工具。厂商原语全部由扩展包提供，工程可在仓库内自定义包，与厂商包使用同一套接口和校验。新增厂商、器件或原语不得在编译器、解释器或通用工具中添加专用分支。见[架构边界](docs/architecture.md#厂商独立与单程序交付)。
- **位流生产只用器件数据。** 单个 `xumi` 自研综合、技术映射、布局布线和镜像编码。显式[数据包](experiments/fabric/contract.md)与设计无关，不含插件、脚本、外部命令、预实现设计或黄金位流。资料不足就明确拒绝。外部工具只做独立对照和旧入口兼容，禁止回退；在隔离环境生产后，另从实际镜像解码并验证行为。
- **器件事实全部来自描述。** 从综合到编码以数据声明行为、局部结构、共享、时钟、时序和配置关系，不按模式名、端口拼写、厂商或板名分派。板级接线独立于器件能力。支持[任意有限的资源组合](docs/studies/fabric-2027-01-01.md#任意组合不等于任意真值表)，不设 LUT 尺寸白名单，不要求存在 LUT，不把搜索阈值当作硬件上限。冻结程序和制包入口后由独立作者只换数据验证。
- **器件表达力与硬件优化同等优先。** 工程决定[面积、均衡、时序各三级](docs/studies/fabric-profiles.md)的取舍，搜索预算另计。九档必须保留相同硬件语义与硬约束，不能靠加拍、放宽时序、减少校验或只增加搜索次数区分。对比厂家按[同等质量的分段与整程判据](docs/studies/fabric-benchmark.md)验收。
- **物理实现与求解算法分离。** 按[分层 PIR](docs/architecture.md#分层物理实现-ir)分开器件事实、映射候选、物理选择和配置意图。算法工作区不进入共享语义，检查器独立核对原始约束。分别验证只换器件描述和只换求解器；不强制逐层复制或序列化。
- **外部依赖显式传入。** 只有随工具链交付的标准库可以约定默认来源。其他源码库和扩展包必须指定路径，包括工程内自定义包与传递依赖。构建工具或包管理器负责发现、获取与选版。Rust 驱动可直接读取显式指定的扩展包，沿清单声明的路径解析并验锁。`xumi` 编译与解释共用已指定的文件和逻辑绑定。禁止隐式搜索目录、读取全局包缓存或在核心执行包脚本。见[依赖边界](docs/architecture.md#外部依赖与构建工具)。
- **脱离 Scala。** Xumi 自己定义语法、类型、参数展开和时序语义。构建与使用核心工具链不依赖 Scala、sbt 或 Scala 编译器插件。Chisel、SpinalHDL 可作研究和外部对照。
- **语义先于优化。** 任何提速都要说明输入、检查强度和可观察行为是否相同。分别衡量编译耗时、仿真速度和生成电路的面积与时序。
- **性能比较同时报告冷、热路径。** 参照[四语言对照](docs/hdl-review.md)，分开报告新进程全量构建、常驻进程首次请求和预热后的修改，写清复用了哪些产物、从哪里计时、验到哪一步。重复启动 CLI 单列，缺少常驻数据时标为未测。用同版副本估计冷启动波动时，各组使用独立可执行文件并轮换次序，避免[文件复用偏差](docs/stage-143-perf.md)。
- **遵循[正式架构](docs/architecture.md)。** Rust 与独立硬件 IR，保留直接 RTL、网表输出和解释、ORC 两条仿真路径。CIRCT 可选。器件时序与原语通过扩展接入。原型和后端默认值不决定语言语义。

## 性能设计原则

新增或修改编译与仿真接口时遵循以下原则。跨版本比较须注明程序修订和工作负载，参照[开发版性能验收](docs/development-validation.md)。

- **区分执行索引与对象身份。** 在同一硬件图或执行计划内用稳定的整数索引访问节点和状态。名称、实例路径和源码位置保留在映射表中，供诊断和导出使用。跨编辑匹配依据对象语义、特化参数和实例路径，不能依赖局部编号。
- **提前确定类型与位宽。** 在编译和展开时解析引用、确定运算与连接位宽，明确扩展、截断和溢出规则。为定宽运算和超宽值保留同一套语义。
- **分离模型与状态。** 同一特化可共享执行计划和已编译代码。每个实例独立持有寄存器、存储和时钟历史。按依赖使缓存失效，编辑后从复位重放。
- **分离仿真核心与输入输出。** CLI 和 JSON 编解码留在接口层。核心接口支持单步和批量执行，批次边界不得改变状态、采样顺序或首错位置。
- **解释器与 JIT 共享硬件语义。** 统一旧值采样、同时提交、复位、未知值和错误处理。分别对照独立预期。记录实际引擎、支持范围及回退原因，保留无需外部 LLVM 的单文件运行路径。

## 当前入口

改紧凑包读取时，`device check` 和 `implement` 必须核对相同的站点、全部开关和写入，首错顺序相同。前者可只统计合法记录，不可跳过未选路径。用 `fabric_compact_check` 对照文件与借用入口，复验跨块头、超长记录、截断和相邻同型站点。用 [`targets/load`](experiments/stage197/load/README.md) 分开衡量检查与完整交付的耗时和峰值。

改逻辑割保留或固定门匹配时，用[仅有一张可编程表的比较器](experiments/stage187/logic/scarce/README.md)和使能奇偶校验复查实际脚序及不可达的接法。按 `pir` 检查 `fabric_scarce` 与 `fabric_heterogeneous`，不能以固定门替代后能放下为由跳过原可编程接线。

修改[物理增量重绑](docs/stage-193-frames.md)须用 `fabric_incremental` 对照常驻、跨进程检查点与整图重建；同时覆盖匿名固定门、可编程表、具名状态和共享驱动。名称相似和路径同长都不能代替逐脚核对。

改[常量出口](docs/stage-188-constants.md)时，分别核对能共享、必须分拆和无路可达三种情形。同值不等于同一条物理导线。用 `fabric_constant_access` 查极性、资源、禁用边与恢复，双套件检查大图中几何最近但不可达的来源。

改联合放置搜索时，用 `fabric_joint` 检查交错声明的长链、反向开关、并列解顺序和原预算。定向可达性只能排除无支持的站点，不能代替布线、共享配置与最终验证。另用[四位复位组合](docs/stage-194-eg4-novel.md)在获准环境复查。核对原程序接入新数据时，在手动 `pir` 打开 [`frozen_devices`](docs/stage-194-frozen.md)，分开记录程序、输入及验收器修订。

改[整字判等](experiments/stage187/logic/word-match/README.md)或[条件直连](docs/stage-187-guarded.md)时，分开核对输入逐位覆盖、条件证明和物理接线。直连不足时复核 `guarded-access-` 保留的选择门与原始反馈。改[同沿输出副本](docs/stage-190-output-shadow.md)时，核对新增资源、首次复位、原反馈、输出延迟和独占导体；不得放宽任意状态复制。改[输出垫整体计时](docs/stage-189-egress.md)须逐角逐侧核对直连 Q、实际发射模式、缺侧和外部窗口，禁止把未知量填零。改[失败定位](docs/stage-196-witness.md)保留原首错与预算，分清实际声明冲突和全图无解。用 `pir` 复验相应的 `fabric_*`，`physical-kits` 从两套隔离程序读回配置。

改[分段加法](docs/stage-187-adder.md)时，分别核对回绕、保留进位和加一；检查物理段间接线、末位引出、超过 128 位的传播与逐输出多角时序。[低位分支](experiments/stage187/adder_entry/README.md)须同时验反相器和首段进位脚，两者各占实际资源。用 `pir` 复验 `fabric_adder`、`fabric_adder_entry` 和 `fabric_adder_timing`，`physical-kits` 从两套程序的实际镜像独立回算。对具体器件须另查每段可用入口及出口。

[第 184～197 阶段](docs/roadmap.md#第-184-至-197-阶段)的[交付边界](docs/stage-184-197.md)：原 [schema 1](experiments/fabric/contract.md) 继续支持。新包用 [schema 2](docs/stage-184-description.md)，先 `xumi device check DIR`，再用 [`device inspect`](docs/stage-196-inspect.md) 定位站点、开关或位址。只有二进制镜像时用 [`device inspect DIR --image FILE`](docs/stage-196-inspect.md#只有镜像和器件目录如何读出真值) 区分实际传输与省零。用 [`--wire` 或 `--wire-id`](docs/stage-196-inspect.md#哪些开关能接到同一根导线) 查入边，保留平行边和冲突位置。与固定写入相容不等于模式已选；同一规则下重编码不能代替独立行为回放。对比完整交付用 [`device diff DIR BEFORE AFTER`](docs/stage-196-inspect.md#比较两次物理交付)，按实例核对具名状态，不按局部网号推断等价。改物理选择须同时核对[九档镜像判据](docs/stage-185-hardware.md)、[双输出共享](docs/stage-187-fracture.md)、[时序缺项](docs/stage-189.md)、[硬接口](docs/stage-190-interfaces.md)、[求解器互换](docs/stage-192-routing.md)和[检查点恢复](docs/stage-193.md)。具名包改[工程禁用开关](docs/stage-188.md#在同一张图上禁用开关)时，按原图重查默认导通、平行边与撤回后的失效。用 [`Fabric::from_description` 和 `Physical::verify_with`](src/fabric/pir.rs) 携带原始声明和实际约束。默认与显式求解器、常驻复用与全量交付都要过同一物理检查。

[普通触发器和表内寄存器](docs/stage-189.md#按实际采样沿验收物理模式)按上升或下降沿匹配。改物理时钟、模式或采样时检查不同沿的发射与捕获、异步释放、非等分波形和修改后的实际配置。改[专用使能与复位](docs/stage-190-reset.md#使能与同步复位直连)时，验复位优先、保持支路身份、控制脚时序与原 D 端方案。使能不足时另用[双状态示例](experiments/stage190/reset/mixed/README.md)核对两种分配顺序、两角余量和实际配置。改具名器件 RAM 时，分别检查[显式全零、未知上电与初值丢失](experiments/stage190/storage/power-up.md)。改[表脚可达性](docs/stage-188.md#按物理可达性安排表脚)时核对方向、两次反相、真值行序及不变的采样时钟。换位选档须保留[原来的可行走线](experiments/stage188/site-order/README.md)，从镜像核对实际位置和全角结论。大图抽样不能声明穷尽。抽样失败后若由回溯找到位置，用[同图走线](experiments/stage197/tdroutes/network.md)比较重新寻路与原布点，不能以更短代替配置、容量和时序复查。仅扩大传输区时，用[原图对照](experiments/stage194/targets/xc7-bank/README.md)确保原可达路径没有被抽样漏掉；[条件读回](experiments/stage191/conditional.md)不能以首次匹配代替唯一性核验。

改[配置组](docs/stage-191.md#只有配置位没有可放置站点)要分开核对触发站点、未用脚和仅记录归属的资源。改[普通帧 MODBUS 校验](docs/stage-191-modbus.md)要查独立重置、跨帧续算与逐记录隔离。改[字标签和逐列校验](docs/stage-191.md#校验按数据字还是按位平面计算)时核对实际字序、地址、补帧、两层校验与增量复用。改[连续帧地址](docs/stage-191.md#连续的帧地址不必逐条计算)时按去掉 ECC 后的数据位数核对来源，查分区填充、全零记录、重叠地址和缓存失效；保留显式逐条记录及原编制包格式。手动 CI 选 `validation=pir` 跑接口、实际九档镜像和整机压力；`physical-kits` 跑[普通与静态 ORC 两套隔离交付](experiments/through197/kits/README.md)。改寻路时按[双族消融](experiments/stage192/queue/README.md)对照实际访问量和交付；[正反向配对](docs/stage-192-queue.md#配对正反向标签保留原来的分向存储)未过采用线，按原修订复跑。选 `targets` 后按[专项范围](.github/targets/README.md#在-actions-运行)分测两族。`196` 复跑[首批工程](docs/stage-196-independent.md)、[第二批工程](docs/stage-196-fresh.md)、[扫描线工程](docs/stage-196-policy.md)和[原始答卷及错稿](experiments/stage196ai/REPLAY.md)。`holdout` 可单跑扫描线工程；公开回归不计独立样本。`ai196` 按[独立修改协议](experiments/stage196ai/host/README.md)先预检再派题，答卷评分期间不移动受测分支。

[安路 EG4S20NG88 与 YADAN](docs/studies/fabric-eg4-yadan.md)为首个新增器件和实板候选。维护者有板，实测未执行；核准连接、恢复方案和操作授权后才可单独上板。获准的本机例外限断网隔离的 TD 数据研究与同机对照，Xumi 仍取自对应修订的 Actions 构建。按维护者决定跳过 [Efinity 厂商对照](docs/stage-197-efinity.md)，保留 Ti60 工程与公开验证。只用正常工具入口和可读数据，隔离环境不挂实物设备。安装、许可、受限数据及原始报告不进入仓库或公开 CI。按[存储](experiments/stage197/tdinit/README.md)与[单表](experiments/stage197/tddata/README.md)对照入口隔离校准、生成和读回，禁止把厂商位流用作原生生产的预制外围。

[第 173～183 阶段](docs/roadmap.md#第-173-至-183-阶段)的[联合验收](docs/stage-183.md)分开记录原生生产、独立镜像恢复、外部对照和[独立修改](docs/stage-183-ai.md)。**iCE40 和 GateMate 均按无板卡条件验收。** 不采购、不安排上板；实板烧写、上电启动与电气行为记为 `not_run`，不阻塞数字验收。按[分项判据](docs/roadmap.md#第-173-至-183-阶段的共同验收)分别核对模型、布线、时序和位流。[器件复验](.github/targets/README.md)用手动 CI 的 `validation=targets` 和 `target_scope` 选择，183 的保留题只在候选冻结后运行。文件解包成功不能代替解码后行为回放。

手动 CI：`validation=delivery` 用两套解包程序核对 [R8 最后一帧](experiments/through183/delivery.md)；`systems` 运行[公开工程](.github/tests/systems/README.md)，`measure` 比较[基线和候选两窗](.github/tests/measure/README.md)。`183` 仅用于冻结后开放的保留题。改原生物理后端同时检查 [资源图](experiments/fabric/contract.md)、[综合](experiments/fabric/synthesis.md)、[布线](experiments/fabric/routing.md)和[编码](experiments/fabric/encoding.md)。`target_scope=data` 隔离制包；`native` 另做无工具生产和独立解码。

**[Xumi 命名与迁移](docs/xumi-migration.md)。** 源码用 `.xum`，外置时序用 `.xumt`，默认清单和锁为 `xumi.toml`、`xumi.lock`。命令、Rust 包及技能名统一为 `xumi`，脚本环境变量使用 `XUMI_` 前缀。旧名只用于原始出处、实际仓库链接和冻结修订的重放，不得为改名重写历史证据。

[自动化测试与发布](docs/release-checklist.md#github-actions从提交到发布)：拉取请求触发 CI，同一请求的新提交取消旧检查。普通分支推送不单独触发；保留手动运行和新版本标签发布。改发布版本时同步 `Cargo.toml` 与 `Cargo.lock`，用 `python3 -B -m experiments.alpha identity HEAD` 读取提交对应的唯一标签。手动运行 Release 只演练；推送新版本标签会在 CI、双构建与回下载核验通过后自动公开，须先获得发布授权。不得用真实标签测试流程。跨平台编译和验证使用 GitHub Actions；运行 [Release](.github/workflows/release.yml) 核对八个目标的实际归档与解包执行，不用交叉编译成功代替运行结果。

[Xmake 插件](integrations/xmake/README.md)随 Xumi 维护，使用 Xmake 3.1.1+ 的 addon 接口，不改 Xmake 本体。修改插件或其依赖的 CLI 时，运行 `XUMI="$PWD/target/release/xumi" xmake lua integrations/xmake/tests/test.lua`，复核多文件输出、增量失效、清单和仿真。插件沿用[独立许可](integrations/xmake/LICENSE)。[单独打包](experiments/alpha/README.md#单独打包-xmake-插件)后按[隔离检查](.github/tests/README.md#验证-xmake-插件归档)测试实际归档。

[Xumi 0.1.0 Alpha 1](docs/0.1.0-alpha.md) 的标签为 `v0.1.0a1`。重放原 XDL 同名发行物必须使用 `612db20c`。两份旧私有发布已撤下，历史复测用 `legacy_v1.0.0`、`legacy_v1.0.1` 或原提交。

[第 166～172 阶段](docs/roadmap.md#第-166-至-172-阶段)的入口见[联合验收](experiments/through172/README.md)与[无 Python 操作清单](docs/python-independence.md)。从仓库外[构建本机验收包](experiments/stage136delivery/README.md)，用解包后的两套 `kit/xumi` 和库根[联验硬件](experiments/through172/README.md#用解包程序复验-166172)。[Alpha 发行包](experiments/alpha/README.md)另核对静态程序和配套源码。改编辑或审阅功能另按[第 165 阶段分组复测](experiments/through165/README.md#用两套解包程序复验)。跨阶段变更按影响另选[四语言迁移](experiments/stage136/README.md)、[六类电路](experiments/iteration/README.md#同一程序的合并验收)或[三类整机](experiments/iteration/systems/README.md)。

- **交付和调试。** 首选[同一工程配置](docs/stage-173.md)及[流式核验](docs/stage-174.md)。按需查询[修改范围](docs/stage-176.md)、[首差波形](docs/stage-177.md)与[时钟反馈](docs/stage-178.md)。改接口后执行 `cargo test --locked --test project_delivery --test stream_check --test assist_context --test wave_cli --test wave_locate --test bench_events --test wiring_typed --test incremental_sim`。新建测试语法是候选，不进入设计 IR。
- **器件实现。** 用 [`implement`](docs/stage-175.md) 和[另一架构](docs/stage-181.md)检查实际输入；[时序](experiments/fabric/timing.md)核对缺弧和正负沿预算。运行 `cargo test --locked --test implement --test fabric_synth --test fabric_pnr --test fabric_configuration --test fabric_timing --test fabric_encode`，再用隔离实现与独立解码核对交付物。
- **写电路。** 用 [`$xumi` 技能](.agents/skills/xumi/SKILL.md)区分新建、扩展、修复和重构。已有信息够用就直接修改；需要补充时只查相关参考或 [`xumi explain`](docs/stage-157.md) 的一个主题。`pos` 要求正值，额外级数可用 [`nat`，开关用 `bool`](docs/stage-158-params.md)。[独立绑定可与方程交错](docs/stage-158-order.md)；局部值先定义再引用。改动后跑 `cargo test --locked --test explain --test statement_order --test value_parameters --test local_types`。
- **类型与布局。** [数值泛型函数](docs/stage-145.md)由输入唯一推导类型，歧义按名消解；[模块载荷](docs/stage-131-types.md)仍显式传入。静态坐标用 [`array_collect`](docs/stage-144-public.md)，局部更新用 [`array_set`](docs/stage-130.md)。改[写入合并](docs/stage-144-ir.md)须核对同址优先级、探针、接线和未知位。运行 `cargo test --locked --test generic_functions --test numeric_functions --test array_collect --test array_fusion --test array_updates --test signed_words`。
- **接口与存储。** [`wiring check`](docs/stage-150.md) 核对同型端点与流合同，`plan` 比较、`emit` 显式生成。`connect` 按[实际端点时钟域](docs/stage-140-connect.md)检查。[存储选择](docs/stage-149.md)须同时检查 [RAM 推断](docs/stage-148-ram-mapping.md)和真实写入。运行 `cargo test --locked --test wiring_cli --test wiring_stream --test memory_generate --test memory_select --test memory_layouts --test memory_contract --test storage_ports`。独立时钟的物理碰撞窗口不能从同刻事件推断。
- **验证。** 设计内 [`verify`](docs/stage-127.md) 使用独立验证 IR。反馈激励与故障缩减用 [`xumi bench`](docs/stage-146.md)，期限与逐笔交付分别查 [`properties`](docs/stage-134-properties.md) 和 [`contracts`](docs/stage-134-contracts.md)。区分[有限日历穷举](docs/stage-152.md)、[SAT 等价](docs/stage-134-equivalence.md)、采样、未触发和未知。运行 `cargo test --locked --test native_bench --test native_contracts --test verify_calendar --test verify_sat --test verify_trials`。
- **审阅草稿。** 用 [`editor edit`](docs/stage-162.md) 生成有版本的覆盖层，[常驻审阅](docs/stage-159.md)每次提交全部修改。[`assist --review --compact`](docs/stage-160.md) 查首差，[带输入的 `trace`](docs/stage-161.md) 查实际选择。核对[修改意图](docs/stage-164.md)、未覆盖接线与 [`mutants`](docs/stage-163.md) 漏检；合入前用 `--full` 和独立预期。`diff.changed` 只指结构。故障包重放不能自动启动外部工具。
- **编辑回归。** 按影响运行 `cargo test --locked --test editor_edit --test editor_navigation --test editor_session --test review_session --test assist_cli --test assist_compact --test trace_cli --test trace_observed --test mutants --test diff_cli --test diff_behavior`。改诊断和检索词另按[历史错稿](experiments/through165/README.md#按盲测留下的诊断复查)核对原反例与提示。
- **工程与交付。** [`project --matrix`](docs/stage-153.md) 批量验收，`--config` 单选；旧入口仍用原根。[`compat`](docs/stage-155.md) 协商格式、验锁和回退，显式获取依赖用 [`vendor`](docs/stage-126-vendor.md)。运行 `cargo test --locked --test native_project --test project_matrix --test project_targets --test compat --test vendor_cli`。版本号不能代替程序修订。
- **成组仲裁。** 用 [`std.stream.group_arbiter`](docs/stage-168.md) 锁定来源至末项握手。修改选源和载荷逻辑要核对[归纳证明](experiments/stage168/proof/README.md)与[同引脚物理成本](experiments/stage168/README.md#复查面积和关键路径)，不能用逐项轮选作等价基线。
- **接线与下游。** [多段路径](.agents/skills/xumi/references/chains.md)用 `wiring emit … chain`，审核每段端点、时钟、状态和实际交付。用 [`xumi export`](.agents/skills/xumi/references/export.md) 区分固定配置检查器和显式可改参 SV；要求导出的规则用 `--require`。运行 `cargo test --locked --test wiring_chain --test rtl_export --test parametric_sv --test parametric_hierarchy --test parametric_checks --test native_properties --test verification`，再按[联验入口](experiments/through172/README.md)在无原工程的下游检查拒绝与恢复。
- **外部工程。** 用 [`rtl_ip`](docs/stage-133.md) 核对合同、实例替换与实际行为。改[寄存器表](docs/stage-131-regmap.md)和[可选互连](docs/stage-151.md)时同时检查软件访问与硬件副作用。目标任务用 [`schema = 2`](docs/stage-133-packages.md) 明列输入与步骤，审阅后才可 `--trust`。`--check` 用当前声明重建。
- **仿真与物理结果。** V1 可选 [`edit_history`](docs/stage-147-edit.md) 或 [`incremental`](docs/stage-182.md)。[激励缓存](docs/stage-147-jit.md)须用当前内容核验，不缓存输出。改[映射](docs/stage-135-mapping.md)或[联合覆盖](docs/stage-154.md)须核对引脚、写沿、位流和多种子；用[实际 STA](docs/stage-135-timing.md)分清同域建立估计、保持和外部路径，黑盒或缺弧不能通过。

[编译期计算](docs/compile-time.md)用 `/` 精确整除，取整用 `$floor_div`、`$ceil_div`。用 `$uint_bits(n)` 求非负整数的最小无符号宽度，`$packed_width(T)` 查类型布局。派生尺寸写在参数列表末尾的 `const`，不对外开放覆盖。同一规则有不同实参时用模块内 `const fn`，不把硬件 `fn` 当作常量函数。方法、名称和类型不跨模块隐式共享。改动时运行 `cargo test --locked --test constant_math --test constant_sessions --test derived_parameters --test const_functions --test packed_width`，核对热编辑后的实际参数、源码位置、预算与四种输出。

[第 103 阶段本地候选](docs/stage-103.md)与[私有发行版 1.0.1](docs/1.0.1.md)的程序版本号相同。用包内修订和[签收记录](docs/stage-103-delivery.md)区分。升级或回退按[迁移指南](docs/stage-103-delivery-upgrade.md)一起切换调用方、库根和锁。改正式组件先运行 [`target/release/xumi catalog check --std --library-root stdlib`](docs/native-catalog.md)，再用新根跑[调用与硬件复验](docs/stdlib-plan.md#如何从清单选到可用实现)。历史用例使用各自冻结的源码和目录，不能把旧结果当成新根的验收。

做[工程预览与候选验收](docs/release-checklist.md)时按[分层检查](experiments/stage77/README.md)核对解包后实际执行的程序摘要。跨构建、历史归档、受控拒绝和可选环境的结果分别报告。改绑定位置时同时验证逻辑 connections 和物理 bound_connections。做大规模回放和计时前注意其他并发构建，保留超时与相同预算的复跑。

改[接收侧恢复策略](docs/stage-67.md)要按外部实际副作用判断，保留结果未决的操作。改[单端口写入对照](docs/stage-68.md)要同时核对接受、实际有效沿与落地，不凭最终读回认定无重复。运行 `sh experiments/stage67/recheck.sh target/release/xumi`，见[依赖](docs/stage-68.md#从仓库根复测)。核对[常量输出](docs/stage-67area.md)时单列首次复位前的未知值、未用输入及动态缺失。

改[单侧热重启](docs/stage-65.md)时分清本地业务、队列与在途确认的保留范围，分别核对交付和恢复。改[物理 RAM 时序或回放](docs/stage-66.md)时逐脚区分原始工具值、器件表与估计，分开检查写入接受和物理落地。从根运行 `sh experiments/stage65/recheck.sh target/release/xumi`，依赖和返回码见[联合复测](docs/stage-66.md#从仓库根复测)。

改[同步复位预算](docs/stage-63.md)先跑 `cargo test --locked --test reset_budget --test io_budget --test timing_hierarchy`。按控制接线检查使用域和沿，分清逻辑负载、物理路径和异步恢复移除。改[双时钟缓冲与重启](docs/stage-64.md)另查停钟、同时沿、排空后的奇偶相位和取消归属。按[复测入口](docs/stage-64.md#从仓库根复测)运行 `sh experiments/stage63/recheck.sh target/release/xumi`，分别核对数字模型、未建模项和时序结论。

改[时序包](docs/stage-57.md)复跑长周期、真实负裕量和漏路径反例，按原始路径时间与报告逐项核对。[双主钟覆盖](docs/stage-61.md)另查每个域、同步复位预算和有效例外。改[多路流水绑定](docs/stage-58.md)须覆盖暂停、复位和逐级移出。改[器件映射](docs/stage-59.md)须对照逐级声明和移位写法。外部工具成功退出、末尾结构检查通过仍可能产生恒零输出，须核对真实驱动和[独立回放](docs/stage-60.md)。评估[参数化状态](docs/stage-62.md)时核对初始未知位、推进沿和中间级的额外逻辑。

改[原生扩展](docs/stage-133-packages.md)先跑 `cargo test --locked --test extension_scope --test extension_session --test extension_binding --test extension_tasks --test native_bind`，再按[联合复测](docs/stage-55.md#55d-验收与复测)检查隔离交付、锁互认、双 RTL 与独立物理模型。`--device` 随仿真请求只校验绑定并执行 Xumi 行为，不能据此判定外部模型通过。

改[源码根或来源图](docs/stage-54roots.md)先跑 `cargo test --locked --test library_roots --test source_graph`。改[工程扩展](docs/stage-54project.md)用 `python3 -m unittest discover -s experiments/stage54project -t .`，再按[合并复测](docs/stage-54.md#合并复测)验证。新增原语用[显式包](docs/stage-54contract.md)，不要在核心、命令分发器或标准库按厂商加分支。分开检查源码权限、物理引脚和数字模型，功能等价也可能掩盖错接。

复核 [iCE40 引脚、UP5K 一拍乘法或 DSP 路径](docs/stage-53.md)用[统一复测](docs/stage-53.md#统一复测)。先区分仿真语言模式和实际硬件，再按原语精确配置、寄存器边界和布线检查。原工具缺失的频率与独立器件库计算分列，禁止由外部延迟推断内部最小周期。改变网表或引脚须重新布局布线。

Rust 默认支持[记录、枚举、组合函数、静态生成与方向接口](docs/syntax.md#rust-具名数据与参数化结构)。修改这些语义时按[第 52 阶段](docs/stage-52.md)复核源位置、类型身份、展开预算、缓存和实际端口。用 `cargo test --locked --test named_data --test pure_functions --test static_generate --test native_interfaces --test native_system` 短测。块 RAM 的主验证目标为 [HX1K-TQ144](docs/stage-52ram.md)。分别报告模型是否能执行、[原始引脚冷启动](docs/stage-52cold.md)、位流回放和[时序覆盖](docs/stage-52coverage.md)。

Rust 默认启用[局部类型、定宽位操作与全积](docs/syntax.md)。使用[标准库索引](stdlib/README.md)查找组件，与用户库共用显式导入规则。硬件与软件常量来自同一张表时，分别用 `xumi expand --config` 生成，按[参数列规则](docs/stage-131-generation.md#从一张表生成硬件和软件常量)对两端执行 `--check`，修改展开器运行 `cargo test --locked --test generation_cli`。按表生成普通 Xumi 时用[模板与拓扑](docs/stage-131-generation.md)或[记录与枚举工具](docs/stage-130-records.md)。变更时按实际层次保留原始输入、来源和端点。

Rust 支持[多时钟层次、事件桥和异步 FIFO](docs/stage-8c.md)、[同钟父子直接异步复位](docs/stage-n1b1.md)、进程内增量构建、双格式 RTL、两级 RTLIL 直出、解释执行与 L0 主钟、接口预算检查。可选 [LLVM ORC](docs/stage-7d3.md) 支持[隐式沿存储](docs/stage-141-ram.md)和[显式多钟事件](docs/stage-141-events.md)。改动时运行 `cargo test --locked --features llvm-orc --test orc_events --test orc_memory --test orc_wide --test orc_width_source --test sim_expansion`。更改端口打包、求值或调度时按[宽算术、存储与异步 FIFO](docs/stage-143.md#用解包程序复验)分别检查高位、未知位、进位和失败恢复。读取 `OrcTrace` 用 `copy_outputs`，不能把打包片数当作端口数。默认与 ORC 构建若并行运行集成测试，必须分开 `--target-dir`，否则子进程可能启动另一版本的 `xumi`。Rust 支持[RAM、ROM、独立读写时钟与同步 FIFO](docs/storage.md#rust-存储与镜像)。Python 原型保留独立对照、跨域通道和二态本机仿真实验。按任务选读相关文档。

| 要做的事 | 从这里开始 |
| --- | --- |
| 推进 Rust 工具链或验收迁移 | 查[分阶段计划](docs/roadmap.md)和[合并验收](experiments/iteration/README.md)。直接验证本次候选二进制的产物，Python 参考结果单列 |
| 推进多文件工程或优化调度 | 查[实施顺序](docs/roadmap.md#实施顺序与依赖)、[跨实例接线规则](docs/syntax.md#rust-跨实例接线)和[工程验收](docs/roadmap-review.md#工程验收条件)。区分端口双向依赖和实际组合环，保持原有握手延迟与逐实例状态 |
| 复刻开源硬件或做系统联调 | 按[系统验收条件](docs/roadmap.md#首个可用版本的系统验收)查 [RISC-V SoC](docs/rv32-plan.md)和 [TPU 与卷积](docs/npu-plan.md)。先固定上游修订、许可、配置、输入和独立判据。按指令提交、协议事件或逐拍结果分别核对，区分上游行为与 Xumi 扩展 |
| 扩展工程规模或测试容量 | 按[五档规模计划](docs/scale-plan.md)分别记录展开实例、共享定义和状态。每条路径单列最大通过规模、首个失败与未执行项，受控拒绝只计入保护测试 |
| 编写或修改[电路示例](examples/README.md) | 只用[现行语法](docs/syntax.md)，提供可用单个 `xumi` 运行的入口和独立预期。基础电路跑 `xumi project examples/xumi.toml --matrix`。复查[三种历史语法](docs/syntax-results.md)使用[原修订输入](experiments/example_history.py)，不能替代当前示例验收 |
| 涉及边沿、锁存、使能、复位或跨域 | 按[时钟设计](docs/clocking.md)核对触发事件，使用[时钟样例](examples/clocks/level.xum) |
| 修改存储器、队列或跨域协议 | 查[存储与跨域验收](docs/storage.md)。核对沿前交付、沿后状态、复位期间的在途项和实际综合端口 |
| 编写时序约束、对接 STA | 按[时序设计](docs/timing.md)将 `@period(…)`、`timing` 和 `.xumt` 归入同一 Timing IR。保留裸 `@域名`，不从注释读取约束。按[目标能力](docs/target-extensions.md)核对覆盖，缺少检查不能判定通过 |
| 添加厂商原语或项目 IP | 查[原语包与模型边界](docs/primitives.md)。新增器件不能在核心分支硬编码，核对控制优先级、模拟视图和实际引脚 |
| 修改硬件节点、图校验、RTL 或 JSON 输出 | 查[硬件 IR 与阶段验收](docs/ir.md)、[双 RTL 映射](docs/stage-rtl-map.md)和[四种输出对照](docs/stage-8a.md)。前端保留类型、原始名称和源位置，各目标的名称转义放在输出器中 |
| 修改签名、约束、实例化或增量编译 | 查 [7a 实现与边界](docs/stage-7a.md)和[模块规则](docs/modules.md)。对照同一输入下的热构建与干净构建，核对 RTL、IR、诊断和失效范围 |
| 从外部项目引入特性 | 先查[调研和设计取舍](docs/studies/README.md)里的来源、已知失效条件和验收用例 |
| 把工程问题反馈给 Xumi | 按[跨领域验证](docs/circuit-validation.md)选取对照，按[语言反馈清单](docs/language-feedback.md)补最小复现、判错方法和下一次决定的阶段。结论回链报告与提交 |
| 设计参数、类型、接口、时序或诊断 | [HDL 特性、历史问题与反例](docs/hdl-lessons.md)、[相近项目与已知风险](docs/related-projects.md) |
| 选择 IR、实现后端、设计性能实验 | [无 Scala 的编译与仿真方案](docs/compiler-evaluation.md) |
| 改进代理协作、测试分层或评估 AI 修复效率 | [五个项目的工程实践](docs/ai-engineering.md) |

从仓库根运行 `git status -sb` 确认工作区，在已有修改上继续，避免覆盖他人的工作。语法原型用 Python 3.10+ 标准库，检查命令从根目录运行。

修改既有实验、性能协议或工程时，按[专项复测入口](docs/validation-history.md)选对应的工具、命令和判据。历史回放必须使用报告指定的程序、库与输入。新增验证入口在对应目录的 README 中说明最小命令和依赖。

## 如何推进一次修改

**同一个问题在同一次工作中解决和验收。** 用问题名称组织工作，把复现、根因、修复、回归和采用决定放在同一条反馈下。分项提交以便追溯。补测或修订继续更新原记录，不再追加字母阶段、复制旧试验目录或把已能处理的缺陷转成下一轮计划。历史编号只用于追溯。确实无法验证时，说明缺少的条件和受影响的结论。

**实现前核对相关开源项目的已知失效条件。** 按实际使用或借鉴的版本查清问题单、修复和回归，区分已确认缺陷、设计限制与未证实报告。把适用风险转成可触发的反例，记录如何规避、独立预期、故障检出和恢复结果；不适用时说明差异。上游修复或工具成功退出均不能替代本项目验收。物理后端从 [PIR 反例清单](docs/studies/pir-regressions.md)开始，随实现补充。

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

- **技能复验。** 入口控制在 2,000 字节内，细节放到按需参考。用本次构建执行 `sh .agents/skills/xumi/scripts/check-examples.sh target/release/xumi stdlib` 检查正文示例和八组工程，带 LLVM 的程序可在末尾追加 `orc`。脚本未覆盖的变更另用实际命令核对。编译器开发规则留在本文件，不要求电路作者加载。
- 分清展开期常量、类型、硬件信号和有状态实例。检查参数边界、特化复用与状态隔离。让展开所读的外部输入可追踪。
- 算术变更分别检查运算结果和连接时的位宽、符号、扩展、截断及溢出。时序变更明确时钟域、复位优先级、采样时刻、延迟、未初始化值和存储器冲突行为中受影响的部分。
- 让错误能被一次定位。诊断提供稳定错误码、源区间、期望与实际值，展开错误附实例路径和关键参数。命令行失败返回非零状态，保留易解析的输出，避免只给后端栈或整段生成代码。
- 在已实现的路径上用同一输入核对独立参考结果、仿真、RTL 与网表。时序测试报告首个失配周期、信号和重放条件。文本快照用于结构检查，行为由独立预期验证。
- 维持[RTL 可读性](docs/rtl-readability.md)。同一请求的同一特化、格式和选项只渲染一次。单目标 `--map` 不得缩减旧双格式映射或四格式网表映射。修改生成器须按[联合交付](docs/rtl-map-delivery.md)核对输出、定位和错误。两种 RTL 默认保留文件和行列来源，局部名体现受驱动对象与用途，不把源码行号写入名字。切换 `--no-source-comments` 不得改变电路。
- 两种 RTL 先分别用各自的语言模式单独解析设计文件，再加载测试台。切换格式时核对增量构建与干净构建，复用同一套独立行为预期。
- 直接门级路径无需先写出再读回 RTL。说明交付的是组合门图、含状态的通用网表，还是指定工艺库的映射结果。遇到不支持的构造应明确报出。

## 按影响范围验证

- **文档**　核对原始链接、版本、相对路径和示例。运行 `git diff --check` 与 `git diff --cached --check`，另查 `git status --short -uall` 中的新文件，这两条差异检查不覆盖未跟踪文件。
- **实现**　用本次构建先跑最小相关测试，再覆盖受影响的调用方。共享语义或 IR 改动要扩展到所有相关后端。核对实际执行的用例，分开报告通过、失败、超时、未证明、工具故障和未执行。
- **优化**　每阶段保留可复现的基线。用相同负载和检查强度交错测量，记录工具版本、环境和逐轮样本。分测冷构建、增量编辑、首条诊断、首个正确输出、纯内核吞吐、端到端耗时与峰值内存。增量结果和干净构建应一致。退化超出重复基线波动时，在当前阶段定位并记录原因。没有可比基线时只报告测量结果。

根指引只保留会改变日常操作的规则。深入调研和设计论证放入 `docs/`，反复出现且可自动判断的问题优先写成测试。

## Rust 构建与回归

在仓库根运行 `cargo build --release --locked`，用 `target/release/xumi examples/adder/next.xum -P W=65 --emit sv` 试编译。改 Rust 后先跑 `cargo fmt --check`、`cargo test --locked --all-targets`、`cargo clippy --locked --all-targets -- -D warnings`。用 `python3 -m experiments.stage5.check_extra --compiler target/release/xumi` 核对全部共同电路和嵌套位宽。带 `--only` 或 `--target` 的运行属于部分检查。

# 第 91 阶段　标准库能用到哪一步

**1.0.1 正式交付 2 个库键、3 个组件和 20 个参数点。** [实验目录](../experiments/stdlib/std/README.md)用同样的导入语法，显式传入后可调用 45 个逻辑组件。其中 3 个与正式组件同名，42 个仅在实验目录提供。另两个入口复用了其中的实现。默认调用、行为样本和正式承诺分别计数。

本页是 1.0.1 的冻结基线，保留当时的大小写和源码例子。当前库见[改名表](../stdlib/README.md#组件改名与迁移)。[当前主分支](stage-91-parameters.md)已取消按这 20 点拒绝其他合法配置的做法。新增用法和兼容边界见[正式库说明](../stdlib/README.md)。

## 实测怎样区分

用[已发布归档及两份程序的摘要](../experiments/patch_release/build.json)核对 1.0.1 静态包、解包文件、冻结修订 `1957cad3` 的正式库源码和同修订普通程序。仓库配套的 `xumi_tools catalog list/check` 负责列公开名、查成员与来源。再为每个公开名生成导入方，完整连接输入、输出和时钟，实例不传参数。核对 IR 里实际子模块、来源路径和默认值，分别生成 Verilog、SystemVerilog、字级 RTLIL、门级 RTLIL。最后由解释器核对[独立引脚预期](../experiments/stage91/library/probes.py)。[逐项记录](../experiments/stage91/library/results.json)包含默认值、声明中的 `where`、实际文件、输入及预期摘要、四种输出归一化后的合并摘要。

| 分别传入的入口 | 键数 | 清单、公开与私有文件合计 | 默认导入并展开 | 解释器样本与事件 |
| --- | ---: | ---: | ---: | ---: |
| [正式根](../stdlib/README.md) | 2 | 5 | 3 | 1,558 |
| [实验分组](../experiments/stdlib/catalog.toml) | 14 | 64 | 45 | 25,615 |
| [trial](../experiments/stdlib/trial.xum) | 1 | 8 | 7 | 3,544 |
| [native.coding](../experiments/stdlib/native/coding.xum) | 1 | 12 | 8 | 1,808 |

两份程序的结果一致。每份程序有 63 次默认调用、252 份输出、32,525 条行为检查，含重复入口。解释器逐条核对全部输出。队列、计数器和掩码 RAM 等还检查首次复位后的沿前值。异步复位或跨域的 4 项按事件检查，双域通道保留同时沿。RAM 先写满再比较全部 256 种掩码的同址冲突，分别读旧值或新值，复位阻止写入并保留数组。冷启动未知位、硬件回放、综合成本、时序和 ORC 均不从这张表推断，另查[时钟与存储实测](stage-91-state.md)和[工程替换](stage-91-projects.md)。

- 分组根有 14 份声明、45 个公开实现和 5 个私有实现。旧 `trial` 入口复用其中 7 个公开文件，`native.coding` 复用 7 个，另有同接口的 [XPopCount](../experiments/stdlib/native/XPopCount.xum) 和私有 XCount8 变体。合并同名同职责的调用后，实验目录为 45 个逻辑组件、46 份公开实现文件。变体的行为对照仅覆盖本次参数。
- 对照[1.0.0 公开实现摘要](../experiments/release_std/catalog.json)，分组根的 XMux、XOneHotDecode 已变更。两份编码声明都带上私有 XIndexValid。[F54 修复](f54-fix.md)单独检查部分未知下标，这里的已知默认向量无法重现原故障。原[逐项合同](../experiments/stage75/contracts.md)与[旧版套件](1.0-stdlib.md)可查历史证据。未打开封存任务。

## 导入与升级

以同一份导入方做对照。裸 `xumi` 未指定根时，63 次逻辑导入都报 `E_IMPORT`。显式指定正式根时，42 个实验独有组件中 40 个缺少键，报 `E_IMPORT`。XCutReady 和 XRoundEven 的键存在但成员未公开，报 `E_VISIBILITY`。其余三个旧调用的迁移取决于参数。

| 正式组件 | 正式范围 | 默认值与旧调用 | 拒绝反例 |
| --- | --- | --- | --- |
| std.flow.XStored | W=1…16，首次同步复位后、已知输入 | 两边 W=8，原默认调用通过 | W=17 |
| std.numeric.XExtend | W=8 或 16，E=3，已知输入 | (8,8) 改为 (8,3)，旧输出端口宽度不匹配 | W=9、E=8，分别覆盖中间值与旧默认 |
| std.numeric.XNarrow | W=9 或 13，N=8，已知输入 | (10,8) 改为 (9,8)，旧输入端口宽度不匹配 | W=10、N=7，分别覆盖中间值与错误目标宽度 |

两次数值组件旧调用均报 `E_TYPE`。显式将顶层参数传入正式实例后，全部 20 个参数点另做 178 条[迁移向量](../experiments/patch_migration/__init__.py)检查。五个表内反例直接对正式模块传参，均报 `E_CONSTRAINT`。旧参数仍有需要的工程应按[迁移说明](1.0.1.md)固定依赖，核对实际接口和时钟。

**只靠撞键诊断保护不了交付边界。** 工具合并正式和实验清单会因重复键报 `E_LIBRARY`。分组实验清单与另两个入口分别合并也会因一份源码有两个所有者而拒绝。给裸 `xumi` 同时传正式根与实验根时，碰到重复键的 5 个调用报 `E_LIBRARY`，另外 40 个只用实验键的调用仍能成功。只允许正式库的构建应只传正式根并核对实际来源，避免额外传入实验目录。

## 42 个实验独有组件的证据

下表只统计实验独有项，按[时钟合同](../experiments/stage75/contracts.md)归类为 23 个组合、15 个同步高复位、3 个异步复位同步释放、1 个异沿电平同步组件。本次这 42 项共检查 22,799 条样本和事件。14 项在头部有显式 `where`。其余项仍可能受正整数类型、通道深度、表达式宽度与展开资源限制，不能从默认值通过推及全部参数。

从已跟踪的 `examples/**/*.xum` 中筛出 20 个直接导入相关逻辑键或 `experiments/stdlib/` 相对路径的文件，分别按默认参数展开。两个 Channel 补齐各自 Clip 或 Flags 依赖。按顶层直接实例的实际实现路径统计，同文件重复实例只算一次。19 个逻辑名出现过，其中 16 个仅在实验目录提供。下表“引用”指其中至少出现一次的实验独有组件数。零表示这组文件未直接使用。该口径包含专门的库示例，与[公开工程抽样](stage-91-projects.md)各自统计。

| std 下的键 | 实验独有 | 引用 | 逐项样本与事件合计 | 下次优先核对 |
| --- | ---: | ---: | ---: | --- |
| arb | 1 | 1 | 219 | 两源竞争下锁定、撤回与交付 |
| bits | 2 | 2 | 388 | 掩码未知位和最低置位选择的宽路径 |
| cdc | 1 | 1 | 59 | 短脉冲丢失与异沿复位释放 |
| coding | 8 | 2 | 1,808 | 非二次幂下标、未知有效位、私有依赖 |
| control | 5 | 0 | 2,536 | 使能、回绕、置位与清除同拍优先级 |
| crossing | 3 | 0 | 2,218 | 停钟、重启和在途事件归属 |
| flow | 1 | 1 | 1,536 | 满槽释放沿的阻塞和额外容量 |
| math | 6 | 0 | 9,638 | 进借位、溢出、动态移位的位宽边界 |
| memory | 3 | 3 | 564 | 掩码首写、未写位、实际 RAM 端口 |
| numeric | 1 | 1 | 1,030 | 舍入进位、负半值、饱和输入宽度 |
| product | 2 | 2 | 122 | 与语言全积写法和目标映射对照 |
| queues | 5 | 1 | 2,000 | 暂停、分发、汇合与逐级屏蔽代价 |
| storage | 1 | 1 | 318 | 浅队列的寄存器成本和满时替换 |
| words | 3 | 1 | 363 | 超宽距离、越界时保留或清零的差别 |

只有 XMaskMerge、XBankSplit、XSignedProduct 和 XDelay 在这 42 项中各被至少两个示例文件直接使用。XDelay 的三个文件包含同一 FrameTags 的两种展开方式。XSignedProduct 的三个文件包含专门的双乘积对照。文件数不能代替不同领域的证据。

## 建议顺序

1. **先核对 XRoundEven 和 XNarrow 的组合及各自参数。** [卷积替换](stage-91-projects.md)暴露正式 XNarrow 无法接受 26 位，保留舍入进位后又需 27 位。按实际位宽分别核对负半值、进位、截限标志和未用输出。保留 FFT 成本反例。缩放策略与流水寄存位置由工程决定。
2. **再审 XMaskMerge、XDelay。** 掩码合并已有[可确定位判据](../experiments/stage78mask/README.md)，须保留等值位、单独的变化标记及资源增量。统一使能延迟已有[级联成本反例](stage-62flow.md)，只承诺推进沿数、整链冻结和无效载荷。为两者分别补跨用途替换、边界参数拒绝和独立修改。XFirstOne 可在出现第二种选择用途后同批复核。
3. **流控与存储保留独立合同。** 先对照 XCutReady 与正式 XStored，满槽释放时能否同拍接收会改变上游行为。浅队列换 XFifo 还会改变结构成本。RAM 与跨域组件另核对实际端口、复位和未写位。均按[收录条件](stdlib-plan.md#从样例到标准库)逐项决定，本轮不扩大正式支持。

## 复测

从仓库根运行。离线检查只需 Python 3.11+ 和仓库文件。单测和双程序重放还需要完整 Git 历史，旧向量生成器初始化时会在临时目录读取 1.0.0 的公开输入。实际编译使用上述两个当前库根。完整重放使用 [1.0.1 发布包](../experiments/patch_release/SHA256SUMS)，归档文件与解包目录 kit 放在同一父目录，普通程序须匹配发行验证摘要。

```sh
python3 -m experiments.stage91.library
python3 -m unittest experiments.stage91.library.test_audit
python3 -m experiments.stage91.library \
  --kit target/v101/revised/published-download/kit --default target/v101/revised/matrix/default/release/xumi
```

默认与[归档](../experiments/stage91/library/results.json)逐项比较。加 `--out target/stage91-library.json` 可将同一基线的新测结果单独保存。脚本和归档见提交 `da82d5fa`。

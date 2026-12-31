# 第 159 阶段：在同一进程连续审阅草稿

用 `xumi --session-v1` 审阅编辑器内存里的源码，可以保留工程和上一次成功预览，不必每改一处就重启、读取整个程序并重新编译原设计。每次仍要按当前内容核对全部输入，并从初态运行选中的测试。只审一次或直接比较文件时，仍用 [`assist --review`](stage-156-assist.md)。

## 给共享采样级加一

从仓库根启动 `xumi --session-v1`，每行发一份完整 JSON。先取[原工程](../experiments/stage124/ports/xumi.toml)在 `left` 附近的源码：

```json
{"version":1,"top":"experiments/stage124/ports/xumi.toml","review":{"plan":"experiments/stage156/review.json","path":"left"}}
```

将回复顶层的 `snapshot` 字符串原样填入下一行的 `review.baseline`。把 `/path/to/xumi` 换成仓库绝对路径。以下草稿把两个实例的采样规则一起改为模 128 加一：

```json
{"version":1,"top":"experiments/stage124/ports/xumi.toml","review":{"plan":"experiments/stage156/review.json","path":"left","baseline":"<snapshot>"},"overlays":{"/path/to/xumi/experiments/stage124/ports/sample_stage.xum":"module sample_stage[W: pos = 3](in clk: clock, in rst: bit, in din: uint[W], out q: uint[W]) { sync rising(clk) reset high(rst) { reg sample: uint[W] = 0 next sample = din +% 1 drive q = sample } }"}}
```

- 本次 `review.selection.selected` 只含 `adjustments`，三个样本都符合预期；`activity` 仍在 `deferred`。展开后仍为 14 位寄存器。看 `review.diff` 查硬件差异，`review.wiring.unchecked_changes` 查未受规则覆盖的改接。
- 给第二行的 `review` 添加 `"full":true`，重发整稿。即使 `review.edit.rebuilt` 为空也会重放两组激励。只有 `ok=true`、`review.status=checked` 且 `review.selection.scope=full` 才代表全部已列检查通过，不证明样例以外的行为。
- 重发第一行撤回预览，`review.status=context` 只表示取得原设计上下文。若撤回时也要核对旧快照，在第一行的 `review` 里保留令牌。任何请求都不会改写源码。

## 复用与拒绝

每次提交**完整的** `overlays`（绝对源路径到源码文本）。遗漏的文件使用原版，不会沿用上次预览。可用源码顶层与显式设计输入，或传工程清单，由清单提供设计参数、库、镜像和时序。测试和合同路径相对 `review.plan` 所指的计划。沿用单次审阅的解释器，激励用计划里的 `sim` 或 `events`，不与普通会话的仿真、导出、捕获或外部扩展选项混用。普通 V1 和审阅工程各自保留独立缓存。

| 回复 | 如何使用 |
| --- | --- |
| `reuse.compiler`、`reuse.reason` | 前者是本次是否已知进程身份。后者为 `first`、`same_snapshot` 或 `inputs_changed`；重新建立不同快照时 `changed` 列出改变的输入类别 |
| `reuse.inputs` | `read` 是本次读取的不同激励路径数，`shared` 是重复引用次数；`retained` 是与上次成功请求逐字节相同、复用文本和摘要的路径数。每个测试仍有独立名字、选择和结果 |
| `reuse.base`、`reuse.draft_from` | 基线与上次基线之间的重建和复用。草稿从 `baseline` 或同快照下的 `previous_preview` 编译，`none` 表示没有草稿。仅保留最近一次成功预览 |
| `review.edit` 与 `review.diff` | 前者是相对上述编译起点实际重建和复用的特化；后者始终比较原版与当前完整草稿，不会因为改过多次而遗漏早先的改动 |

同一程序、工作目录、设计输入和计划下，CLI 与 V1 的快照可以互用。CLI 的 `--baseline` 读**完整报告文件**，V1 的 `review.baseline` 读**令牌字符串**。跨进程只能复核令牌，不能共享内存。源码、计划、接线、镜像、工程锁或任何激励变化后旧基线失效；先修复无效输入或锁，再取新快照。不能用改动后的测试悄悄替换旧预期。

`ok=false` 时看顶层 `diagnostic`。过期令牌报 `E_STALE`，若令牌对应最近成功快照，`diagnostic.changed` 可指出变化类别。锁本身无效时先报 `E_LOCK`。测试、接线或预算失败报 `E_REVIEW`，查 `review.tests`、`review.wiring` 与 `review.budget.violations`。失败不覆盖成功预览，修正后可以直接重发。只要一次请求失败，进程读完输入后退出 1，后续有效请求仍逐条回复。

## 验收

[回归与隔离命令](../experiments/stage159/README.md)使用 `5234b159` 的普通优化程序，在无 Python、无仓库的只读工程中用两个进程互验快照。错接后第 2 拍沿后 `left` 应为 0、实为 5，来源合同同时拒绝；双份寄存器行为正确但状态 28 位，超过上限 14 位。非法语法和超预算后恢复原正确稿，两个测试分别检查 3、2 拍，复用上次成功预览的全部特化。切换为 `4a0af7b5` 创建的令牌时拒绝，换回本程序令牌通过。

[Rust 用例](../tests/review_session.rs)另核对三项测试共享一份六拍输入、只改一份文件后不沿用上次另一份草稿、同长同修改时间的替换、镜像和显式时钟回放。[系统调用记录](../experiments/stage159/README.md#从系统调用核对读取次数)中，连续三次查询仅打开自身一次、打开同一份六拍激励三次。两核交错样本和测量边界见[连续审阅耗时](stage-159-perf.md)。

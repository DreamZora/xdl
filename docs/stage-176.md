# 第 176 阶段：第一稿之前先分清调用点与共享定义

只改一处实例的参数，和改这个实例使用的共享电路，可能影响不同的端口。用原生 `assist --context` 查询当前设计，带上 `--review` 则在**实际受审草稿**上查询同一组信息。无需先导出 IR、生成 RTL 或执行 Python。

## 一处调用和两处调用

从仓库根试[双通道工程](../experiments/stage162/panel.xum)：

```sh
xumi assist experiments/stage162/xumi.toml --context --path panel.other.saved --limit 1
xumi assist examples/mapping/xumi.toml --config split --context --path TraceTop.right.count
```

第一条只展开一个信号。右路寄存器可达 `panel.right`、`panel.any`；修改共享声明还可能影响 `panel.left`。查看 `context.instances` 时，区分父文件第 5、6 行的两次调用和同一个 `capture[MODE=1]` 特化。第二条中左右步长为 1 和 3；切换到 `shared` 都为 1。实参相同不共享寄存器；实参不同仍可能共用源码。

也可以直接用 `xumi assist top.xum --lib child.xum --context`。工程方式用自身配置、库和锁。返回的 `project.identity` 对应 `project --plan` 的基线配置，`snapshot` 则还绑定审阅计划、输入、程序和目录。后者才能作为审阅快照；前者不能用来代表尚未写回的草稿。

## 从首差到实际草稿

```sh
dir=experiments/stage164
base=$(mktemp)
review() {
    xumi assist "$dir/hold.xum" --context --review "$dir/fix.json" --path value "$@"
}
review > "$base"
review --baseline "$base" --replace "$dir/hold.xum=$dir/partial.xum" --full
review --baseline "$base" --replace "$dir/hold.xum=$dir/fixed.xum" --full
```

第一条查询能成功返回，即使原设计没有满足新要求。`review.context.first` 显示 `stall` 第 3 拍停采清空失败。只修停采的草稿返回 1：`priority` 第 2 拍同时清空和采样时仍输出 5 而非 0。第三条重新提交完整草稿；应返回 0，三个测试全跑。换成不存在的引用则返回 2，只报当前诊断。错误不会写回源码或提升为新的通过快照。

修复看旧反例能否复现和新行为是否命中，扩展看新见证和未改支路，重构在同一激励下比较完整观测。独立预期仍由[工程计划](stage-164.md)给出，不从待测草稿推导。`review.intent` 列实际证据和缺口；`review.selection` 列重跑与暂缓，`review.wiring`、`budget` 查实际来源和代价。提交前用 `--full`；即使全部通过也只覆盖给定判据。

## 读取报告

`context.format = xumi-edit-context-v1`。常驻 V1 使用 `{"version":1,"top":"experiments/stage164/hold.xum","review":{"plan":"experiments/stage164/fix.json","context":true,"path":"value"}}`，在 `review` 中可选 `config`、`example`。后续给出 `review.baseline` 与完整 `overlays`，见[常驻审阅](stage-159.md)。

| 字段 | 读取方式 |
| --- | --- |
| `view`、`criteria` | `baseline` 或 `draft`，计划内的测试、修改意图、触发条件、接线合同和上限。未给计划时判据为空。 |
| `instances` | 实例路径、定义符号、实参、类型实参、时钟域与复位。子级 `call` 带父级调用位置、控制接线和域绑定。小工程列全部；大工程列相关调用、祖先和共享调用示例。 |
| `signals` | 以完整信号路径索引。类型、宽度、布局、接口、域、位置及直接 `data`、`control` 来源。来源路径可再次传给 `--path`。 |
| `impact` | 指定路径或首差时列单实例和同一源码声明同名信号的可达输出。不随展示上限裁剪。含存储读口时 `basis=static_memory_incomplete`，不能据此排除其他输出。实际选测依据新旧图及审阅规则，不依赖此字段。 |
| `files`、`source_bytes` | 每文件不超过 4096 字节且在 32 KiB 总源码预算内时给全文；否则给调用、声明与驱动的可用行号与文本。按 `complete` 和原始 `bytes` 判断是否需读原件。`source_bytes` 指展示的源码字节，不是整个 JSON 长度。 |
| `example` | 按所见存储、时序、参数或基本语法选择当前程序内检查过的示例；可指定 `--example TOPIC`。返回规范主题名和完整的 [`explain`](stage-157.md) 源码。 |

未指定路径时从首差或顶层输出开始。默认展示 64 个信号。若 `truncated` 为真，使用同一 `--baseline` 换路径或提高 `--limit`（最多 4096）。有草稿时补读也要重新传入全部替换。与审阅合用时，`review.context` 只保留首差、历史和阻塞诊断，避免重复源码；原 `--compact` 入口不变。带电平锁存器的设计沿用审阅图的拒绝条件。

## 验证

[预登记的复跑入口](../experiments/stage176/README.md)核对单路、共享修改、重构、失效、越区和恢复；[双探头](../experiments/stage176/probes/README.md)在同一错稿上对照错接来源与第 34 个事件。独立保留工程和 AI 成对修改按第 183 阶段另行判定。

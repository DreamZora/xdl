# 改调用点还是共享定义？

已有信息够用时直接改。否则从技能目录运行，`x` 指向工程指定的 `xumi`：

```sh
pair=assets/pair
"$x" assist "$pair/counter_pair.xum" --lib "$pair/counter.xum" \
    --context --path counter_pair.right.count --example sync
```

- 看 `context.instances` 的 `path`、`call`、`parameters` 和 `domains`。两路 `W=4`，左路 `START=0`，右路为 1。只改右路起始值就改右路调用；改共享计数逻辑要验证两路。
- `context.signals` 给出类型、域、驱动位置、数据与控制来源。对照 `impact.instance_outputs`（只有 `counter_pair.b`）和 `shared_outputs`（还有 `counter_pair.a`）。这是静态可能范围，不证明动态差异。
- `files[].complete` 为真时直接读 `text`，否则按 `lines` 中的行号补读。大图改用具体 `--path`；`truncated` 时按需提高 `--limit`。`example.source` 是当前版本可直接运行的 `explain` 示例。
- 工程用 `"$x" assist xumi.toml --config NAME --context`，不再重复传库和参数。不带路径默认从顶层输出展开。

## 按工程判据检查草稿

这里故意把停采时丢清空的版本当基线。将报告写入新文件：

```sh
review() {
    "$x" assist "$pair/counter_pair.xum" --lib "$pair/fault/counter.xum" \
        --context --review "$pair/review.json" --path counter_pair.left.count "$@"
}
base=$(mktemp)
review > "$base"
review --baseline "$base" --replace "$pair/fault/counter.xum=$pair/counter.xum" --full
```

基线 `review.context.first` 在 `paused` 第 4 拍，`a` 应为 0、实际为 1。
先看 `context.criteria` 的修改意图和触发条件，再看草稿的 `review.intent`、`wiring`、`budget` 和 `selection`。本例两组测试、四个来源和八位寄存器上限都要过。每次传齐全部替换；`--full` 重跑计划内所有测试，不写回源文件。基线失效就重新查询。解析失败时无当前上下文，不能沿用上份成功报告。

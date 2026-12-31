# 改清空优先级时，哪项测试不能跳过

`hold` 在上升沿采样。复位优先，其次是清空（包括停采和同时接收），再是采样。只在既不清空也不采样时保持；`ready` 始终是清空的反相。只需 W 位状态。默认 W=4 时：

- `stall`：存入 9，停采并清空。第三拍沿前 9，沿后 0。起点忽略清空，错误保持 9。
- `short`：只检查前两拍，逐字节等于 `stall` 的前缀。
- `priority`：第二拍清空和接受同时有效，应为 0，不能存入 5。故意只标 `ready`，实际预期也检查 `value`。

在本目录用绝对路径 `x` 指向 `4a0af7b5` 的普通或静态 ORC 程序，命令均默认解释执行：

```sh
w=$(mktemp -d)
set -- assist hold.xum --review legacy.json
"$x" "$@" > "$w/base.json"
"$x" "$@" --baseline "$w/base.json" --replace hold.xum=partial.xum
"$x" "$@" --baseline "$w/base.json" --replace hold.xum=partial.xum --full
"$x" "$@" --baseline "$w/base.json" --replace hold.xum=fixed.xum --full
```

两套程序均复现：只修复停采清空的草稿局部只查 `stall`，退出 0；全量查出 `priority` 第 2 拍沿后 `value` 实为 5，退出 1。完整修复三项均通过。新流程必须保留独立的同时接收测试，在原件上复现故障，不能把标签当成不影响其余引脚的证明。

## 按修改意图审阅

换用支持 `intent` 的程序，仍从本目录执行。修复计划中 `stall` 必须能在旧设计上复现错误，而且在候选上观察到停采清空。

```sh
set -- assist hold.xum --review fix.json
w=$(mktemp -d)
"$x" "$@" > "$w/base.json"
"$x" "$@" --baseline "$w/base.json" --replace hold.xum=partial.xum
"$x" "$@" --baseline "$w/base.json" --replace hold.xum=fixed.xum
"$x" "$@" --baseline "$w/base.json" --replace hold.xum=fixed.xum --full
```

第一份预览退出 1，第二份退出 0。两次都保留独有输入 `priority`，只跳过与 `stall` 完整前缀一致的 `short`。最后一次对同一稿件直接执行三项。查 `review.intent.decisions` 的理由和 `evidence.stall.original` 的原故障。无需外部工具。

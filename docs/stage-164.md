# 第 164 阶段：按修改目的验证草稿

清空和采样同时有效时，清空必须优先。只看停采时的清空，就会错过同拍写入 5 的故障。用 [fix.json](../experiments/stage164/fix.json) 固定原故障和优先级检查，从仓库根执行：

```sh
x=target/release/xumi
p=experiments/stage164
w=$(mktemp -d)
set -- assist "$p/hold.xum" --review "$p/fix.json" --compact
"$x" "$@" > "$w/start.json"
set -- "$@" --baseline "$w/start.json" --replace "$p/hold.xum=$p/partial.xum"
"$x" "$@" > "$w/partial.json" || test "$?" = 1
"$x" trace "$p/partial.xum" --sim "$p/conflict.jsonl" --mismatch "$w/partial.json" --json
```

原件在第 3 拍应清零、实际保留 9。半修复稿解决了这一种清空，但第 2 拍同时接收时仍输出 5。即使把后一项标为只关心 `ready`，审阅仍保留其不同的激励，检查全部预期。用同一快照提交完整修复：

```sh
set -- assist "$p/hold.xum" --review "$p/fix.json" --baseline "$w/start.json" \
    --replace "$p/hold.xum=$p/fixed.xum"
"$x" "$@"
"$x" "$@" --full
```

前者执行两项，暂缓一份重复前缀。后者独立执行三项，都应返回 `review.status=checked`。只有 `selection.scope=full` 才表示这份计划全部执行。两次都不写回。常驻使用[同一份计划](stage-159.md)，把返回的 `snapshot` 放进下一条请求的 `review.baseline`。

## 给审阅计划加一个判据

在原有 [review 计划](stage-156-assist.md)的顶层加入如下对象。省略 `intent` 仍按原先的输出标签筛选。

```json
{
  "intent": {
    "kind": "fix",
    "witness": "stall",
    "triggers": {
      "stall": {"domain": "default", "inputs": {"flush": 1, "take": 0}}
    }
  }
}
```

| kind | 需要什么证据 |
| --- | --- |
| `fix` | `witness` 指定一项原设计确实失败的测试，首差必须有明确期望。若该项列了 `outputs`，首差还必须属于这些引脚。候选须消除失配并通过其余选中检查。只给原本通过的输入会报 `original_failure_not_reproduced` |
| `feature` | `witness` 指定一项含新行为预期的测试。由工程提供新判据，不要求旧设计产生新结果。不能只给全是未知值的观测 |
| `refactor` | 不指定 `witness`。除独立预期外，逐行比较可信旧版与候选，连没有写期望的行、沿前值和显式事件的逐位已知性也比较。这里只核对给出的轨迹，不是形式等价证明 |

可选的 `triggers` 按测试名指定必须采到的输入组合。隐式单钟用当前域，显式时钟须指定顶层域。只计正常捕获沿，不计复位、异步释放保持期、反向沿或停钟；组合电路按输入行计。触发后必须有已知的沿后预期；修复题的触发不得晚于原首差。查看 `review.intent.evidence` 的 `first_trigger.index` 和 `observed`。输入条件命中不等于下游一定写入；查实际控制和归属用[实测追踪](stage-161.md)。

## 什么时候不能跳过测试

- 先按新旧两张完整逻辑图判定影响，另保留故障见证、指定触发、原来检出错误的测试和未分组测试。影响不明、接线失败或已有覆盖缺口时执行全量。
- 不相交的引脚标签还不够。只有相同回放模式、从同一初态开始，输入与预期逐字节等于另一必跑项的完整行前缀，且含输出预期时，才允许暂缓。看 `review.intent.decisions` 的 `run` 理由或 `defer` 与 `covered_by`。一份独有输入即使只改变未标出的引脚，也要运行。
- `intent.mutations` 可填相对计划的 [xumi mutants 报告](stage-163.md)路径。它只增加检查义务，不替代候选实测。逐项核对原检出测试的名称、激励、模式和实际特化；来源规则和逻辑预算也要能拦下相应变体。含漏检或未决状态时，先补全测试并重新生成报告。修改报告后旧快照失效。
- `review.intent.uncovered` 列出未覆盖的改接、未触发的前提、未复现的故障、重构偏差和变异检测缺口。有缺口即拒绝，不能以 `--full` 绕过。若是输入或快照无效，先看顶层诊断。CLI 退出 1 表示候选未通过，2 表示请求或前提错误。

[独立复验结果](stage-164-integration.md) · [基线和反例](../experiments/stage164/README.md) · [常驻回归](../tests/review_session.rs)

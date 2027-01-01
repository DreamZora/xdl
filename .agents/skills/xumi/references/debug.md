# 先复现首差，再验完整修改

定位[修改范围](context.md)，抓[首差波形](wave.md)。多钟反馈用[测试台](bench.md)，反复改稿用[增量仿真](incremental.md)。

所有命令从技能根目录开始，`x` 指向目标程序。用用户自己的设计时保持顶层、库、参数、镜像和时钟方式不变。

## 先写能判错的激励

- `--sim`：组合电路每行一个输入；同步单钟每行一个有效沿，不传时钟电平。第一拍按设计复位。需要观察旧值时，从第 2 拍起给 `before`，沿后值用 `expect`。例如[计数器激励](../assets/pair/test.jsonl)的第 4 拍：
  ```json
  {"inputs":{"rst":0,"clear":1,"take_a":0,"take_b":1},"before":{"a":1,"b":2},"expect":{"a":0,"b":1}}
  ```
- `--events`：每行给所有时钟电平和输入，第一行建立电平历史，不凭空产生边沿。只比较事件后 `expect`，不用 `before`。未完全初始化的输出可以是 `null`，需要逐位观察时用 `--known-bits`。见[同时沿与停钟](../assets/crossing/alarm_bridge.jsonl)。
- JSONL 每行一条完整记录。按实际端口名给齐输入；提供预期时给齐该相位的输出，数值用非负位型。末行 `status=ok` 还要核对 `checked`；只提供输入得到的是轨迹。检查有效沿、未知位、首个偏差以及完整回放，不以最终值相同代替。
- [带反压的流水](../assets/stream/pixel_pipe.jsonl)：按非复位沿**之前**的 `valid & ready` 计交付。像素 170 在阻塞期间必须保持；第 5 拍沿前交付 170，同拍接收 205，沿后队首变成 3。不要用沿后值给刚交付的事务记账。

## 实操：清空怎么会失效

[故障版](../assets/pair/fault/counter.xum)在停采时忽略清空。[普通三拍](../assets/pair/smoke.jsonl)能通过，五拍检查才暴露错误。以下第二条仿真预期退出 1；保留它的标准错误，给 `trace` 使用。

```sh
p=assets/pair
tmp=$(mktemp -d)
set -- "$p/counter_pair.xum" --lib "$p/fault/counter.xum"
"$x" "$@" --sim "$p/smoke.jsonl"
"$x" "$@" --sim "$p/test.jsonl" 2>"$tmp/first.txt" || test "$?" = 1
cat "$tmp/first.txt"
"$x" trace "$@" --sim "$p/test.jsonl" --mismatch "$tmp/first.txt" --history 3 --json
```

第 4 拍沿后 `a` 应为 0、实为 1。追到 `counter_pair.left.count`，采样前 `take=0` 选择了保持分支，清空被挡住了。静态查询只列可能来源；带输入的追踪才反映实际选择。没有独立写入要求时不能仅凭最近一次写入推断漏写。

## 先预览，再做全量检查

以下命令接上段。候选用[修复版](../assets/pair/counter.xum)覆盖故障文件，原件不变。不要在用户工程里覆盖源码来试错。

```sh
"$x" assist "$@" --review "$p/review.json" --compact > "$tmp/base.json"
"$x" assist "$@" --review "$p/review.json" --compact --baseline "$tmp/base.json" \
    --replace "$p/fault/counter.xum=$p/counter.xum" --full
"$x" diff "$p/counter_pair.xum" "$p/counter_pair.xum" --json \
    --old --lib "$p/fault/counter.xum" --new --lib "$p/counter.xum"
```

读 [review.json](../assets/pair/review.json)：`intent.kind=fix` 要求原稿在 `paused` 确有错误；`triggers` 检查清空且停采真的发生。功能变更用 `feature` 和新行为见证 `witness`；等价重构用 `refactor`，不填 `witness`，按相同输入比较两版。接线意图由[独立合同](../assets/pair/wiring.json)给出。

- 取快照成功是 `context`。候选应有 `status=checked`、`selection.scope=full`，两个用例都通过、四个端点都匹配、状态共 8 位。查看 `wiring.unchecked_changes` 和 `intent.uncovered`。若报 `E_STALE` 先核对输入变化再重取快照。
- `diff.changed=true` 只说明结构有变化，退出 0 不证明功能等价。只换某侧源文件时，`--old` 和 `--new` 后分别给该侧参数及依赖。
- 需要批量改端口时，`xumi editor edit --project xumi.toml` 取编辑快照，使用带版本计划预览。不要混用编辑快照与审阅快照。

## 测试本身能抓住这个错误吗

对**正确设计**应用[故障计划](../assets/pair/mutants.json)。公开检查只有三拍，停采清空是额外探针。预期第一次返回 1，`missed` 含 `clear_blocked`；重放返回 `reproduced`，表示故障复现。

```sh
p=assets/pair
tmp=$(mktemp -d)
set -- mutants "$p/counter_pair.xum" --lib "$p/counter.xum" --plan "$p/mutants.json"
"$x" "$@" > "$tmp/report.json" || test "$?" = 1
"$x" "$@" --replay "$tmp/report.json"
```

将独立探针移入正式测试后再复查。未触发、未知、超时与有界未见反例均不能算作已证明。

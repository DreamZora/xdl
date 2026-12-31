# 第 128 阶段　两版电路最早在哪里不同？

[写端口](../experiments/stage128/public/writer.xum)把一条命令存在槽里，等接收端就绪再写出。[改动版](../experiments/stage128/public/miswired.xum)把数据接成了等宽地址。两版最后一次读回都是 13；用同一份输入，分别比较槽内值、总线输出和每笔写入：

```sh
xumi=target/release/xumi
d=experiments/stage128/public
"$xumi" diff "$d/writer.xum" "$d/miswired.xum" --sim "$d/writes.jsonl" \
  --state held --transaction 'wvalid&ready:waddr,wdata'
```

| 观察点 | 第一次变化 | 为什么不能只看这一处 |
| --- | --- | --- |
| 槽内 `held` | 第 2 拍沿后，27 → 0 | 地址 0 只读，这笔请求只报错 |
| 总线 `wdata` | 第 3 拍沿后，169 → 4 | 第 4、5 拍接收端都没有就绪 |
| 实际写入 | 第 6 拍沿前，地址 4 的数据 169 → 4 | 14 拍共四笔写入，两笔不同，最后一笔相同 |

[结构报告](stage-113.md)指向 `writer.held`，两版都声明 25 位寄存器。通用综合把错接后相同的寄存器合并了，实际触发器从 25 位降到 17 位。这里资源减少恰好是功能出错的后果。

## 选观察点和采样时刻

`xumi diff OLD NEW` 仍可按[两侧工程选项](stage-113.md#比较参数依赖和工程版本)只看结构。加 `--sim FILE` 或 `--events FILE` 后，两个解释器各自从初态运行，每行只读取一份共同输入。用 `-` 读标准输入。观察选项对两侧都生效。

- **共同激励。** 每行一个 JSON 对象，`inputs` 对两侧分别校验。已有的 `before`、`expect` 是**旧版**的完整外部输出预期，用来确认基线，不能随改版一起改变。任何一行缺引脚、重复、越位、预期错误都中止比较。输入和结果中的整数不截成 64 位。
- **隐式沿** `--sim`。组合电路只看 `after`。单沿同步复位电路首行必须复位，只有 `after`。随后每拍用本拍输入和旧状态求 `before`，一起更新后再求 `after`。第 N 拍沿前不一定等于第 N−1 拍沿后。
- **显式事件** `--events`。每行给出所有时钟的当前电平，第一行建立基准。每行都比较提交前后两个观察值，多个同时沿只提交一次。输入文件只支持沿后预期 `expect`，其中 `null` 表示该引脚至少有一位未知。两版比较会进一步核对每一位是否已知，不把两个 `null` 当成相同的字。
- **引脚和状态。** 默认比较两侧全部同名同宽输出，集合不同时用可重复的 `--observe PIN` 指定共同输出。用 `--state PATH` 额外观察展开后的具名信号，例如 `horizontal.held`；路径相对各自顶层，不能用局部节点编号。探针只进入独立的仿真模型，不增加实际端口或硬件。整个 RAM 的内容不是一个信号；核对写副作用时应选实际写使能、地址、数据及掩码。

## 区分插拍和错位

[双轴控制器](../experiments/stage113/synth/axis/old.xum)只在[横轴](../experiments/stage113/synth/axis/new.xum)插了一拍。以下三拍足以看到危险：横轴确实晚一拍，但执行信号没等它。

```sh
axis=experiments/stage113/synth/axis
"$xumi" diff "$axis/old.xum" "$axis/new.xum" --lib "$axis/sample_word.xum" \
  --sim - --state horizontal.held --delay pan_cmd=1 \
  --transaction execute:pan_cmd,tilt_cmd <<'EOF'
{"inputs":{"rst":1,"pan":0,"tilt":0,"launch":0}}
{"inputs":{"rst":0,"pan":37,"tilt":6,"launch":1}}
{"inputs":{"rst":0,"pan":0,"tilt":0,"launch":0}}
EOF
```

第 2 拍沿后横轴由 37 变成 0。新版第 3 拍沿后能看到 37，移一拍比较的唯一一对相同；然而第 3 拍沿前已经执行了 `(0,6)`，旧版执行的是 `(37,6)`。

- `--delay PIN=N` 按非复位有效沿比较**沿后**输出。N 为正时新版晚 N 拍，为负时旧版晚相应拍数。每次复位重新配对。只统计有重叠的部分，`tail` 是较早一侧在复位或轨迹末尾未等到另一侧的样本数。不会从结构距离推断请求交付时间。
- `--transaction 'VALID&READY:DATA,TAG'` 按每侧实际交付的顺序比较。冒号前为一个或多个一位正逻辑控制，沿前全部为 1 才采样；冒号后为按名字比较的载荷引脚。控制和载荷可来自顶层输入、输出。可重复声明多个通道。沿号不同、内容相同记入 `shifted`；停顿期间不重复消费。复位截断配对，上一段未配对项不能拿下一段的交付补齐。
- 以上两项在多时钟电路中用 `--clock CLK` 选定同一顶层时钟引脚。两侧须能唯一确定相同的触发沿、复位引脚、极性和模式。停钟和重复电平不推进；异步断言、同步释放按解释器的[有效复位动作](../src/sim/events.rs)处理。绑定到哪个交付时钟、哪些控制才代表落地，由工程指定。只有请求端的握手无法证明外部存储真的被写入。

## 用 JSON 区分差异、未知与未配对

加 `--json` 后保留 `xumi-diff-v1`。只作行为比较时，退出 0 表示比较完成，可以有差异。另选[综合或物理预算](stage-136.md#同一次改动的五类证据)时，超限返回非零。顶层 `changed` 只表示结构变化；同时给出激励时另有 `behavior`，记录 `mode`、`engine`、行数 `rows`、带旧版预期的行数 `checked_old`、观察点和所选时钟。

- `before`、`after` 分开统计原始输出，`state` 汇总两相探针。另看 `delays[引脚名]` 和 `transactions[通道序号]`。每组的 `compared`、`differences` 分别计比较和不同的值数；事务按笔计，不按字段数计。
- `first_difference` 给出第一个可判别差异的行号 `index`（从 1 起）、`phase`、信号、输入和两侧值。输出与探针带两侧实例路径、文件、行列。非同拍比较带 `old_index`、`new_index` 和两侧输入。完全已知的值为无符号整数，部分未知的值给出 `width`、`value`、`known`，未知位置的数据记零。
- 每组 `status` 区分 `matching`、`different`、`unknown`、`untriggered`。如果某次沿前无法判定是否交付，事务序号从该沿到下次复位都不可信，查看 `first_unknown_control`、`skipped_edges`。即使有确定差异，`unknown` 计数仍保留。
- 载荷已有配对部分相同且已知，但存在未配对事务时，通道状态为 `unmatched`。查 `unmatched_old`、`unmatched_new` 和 `first_unmatched` 分辨复位截断与轨迹结束；不能据此认定永久丢失。观察到不同值或通道状态为 `unmatched` 时，`behavior.different` 为真。它为假时仍要检查各组是否触发、是否已知以及尾部覆盖。有限回放不证明等价。

## 保存故障，验证修复

```sh
tmp=$(mktemp -d)
"$xumi" diff "$d/writer.xum" "$d/miswired.xum" --sim "$d/writes.jsonl" \
  --state held --transaction 'wvalid&ready:waddr,wdata' --capture "$tmp/case.json" --json
"$xumi" diff --replay-bundle "$tmp/case.json" --json
"$xumi" diff "$d/writer.xum" "$d/writer.xum" --replay-bundle "$tmp/case.json" --json
```

1. `--capture` 需要新文件名。发现行为差异、未配对或运行期错误时，保存两份设计源码、逻辑绑定、参数、约束、镜像、比较规则与完整激励。构建失败时尚未形成两版模型，不生成该包。普通比较可以使用显式扩展包；故障包不冻结扩展清单，不能与 `--extension` 同用。
2. 不给 OLD、NEW 就只用包内输入重建和重放。成功时 `behavior.reproduced=true`，包括准确重现运行期错误的情况；改过包内数据会报 `E_BUNDLE`。`xumi-diff-bundle-v1` 和单个仿真请求的 `xumi --replay-bundle` 不混用。
3. 给出 OLD 和修复后的 NEW 时，先核对旧版快照。旧版源码、路径或输入不符报 `E_STALE`。最后一条命令用原设计代替修复版作对照，`baseline_verified=true`，重新走完 14 拍、四笔写入。实际修复时将第二个文件换成自己的新版，照常传入库和参数。比较错误退出 1，诊断写入标准错误，不输出半份 JSON。

## 复测

原生实现 `2a88b278`。[CLI 回归](../tests/diff_behavior.rs)覆盖只在沿前不同、双钟同时沿与复位释放、不同局部未知位、129 位层次工程、故障包篡改与错误恢复。[公开工程](../experiments/stage128/public/README.md)在隔离环境内运行，对照七版电路的四种输出综合前后共 56 条回放。双轴工程 257 拍中，按固定延迟对齐的 250 对均相同，按执行信号采样的 166 笔全都错位。

[独立分拣机](../experiments/stage128/held/README.md)从一个槽改为两个槽，停顿使写入推迟的拍数不再固定。每档隐藏输入接收 54 件，复位取消 3 件，写入 51 件。草稿第 2 笔错写，两份独立首稿都修正了同时替换时新旧货物的次序；修复后 51 笔写入时刻仍全部移动。一次行为比较直接报告了配对关系，但在这道短题中标准输出比结构比较加两条仿真轨迹还多 1,064 字节，不能用单题推断效率。

```sh
cargo test --locked --test diff_behavior --test diff_cli --test diff_paths
cargo build --locked --release --bin xumi
python3 -m experiments.stage128.public.check target/release/xumi
python3 -m experiments.stage128.held.check target/release/xumi
```

Python 仅用于宿主验收。比较、保存、重放和修复检查只需要 `xumi` 及相应设计输入。

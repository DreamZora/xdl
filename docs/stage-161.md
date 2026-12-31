# 第 161 阶段：从错值追到选中的分支和实际写入

输出是 165，读它的那一刻另一个时钟正在把 66 写进同一块 RAM。哪一次写入提供了这个 165？从仓库根执行：

```sh
x=target/release/xumi
d=experiments/stage161
"$x" trace "$d/lanes.xum" --events "$d/lanes.jsonl" \
  --path q --sample 10 --history 9 --reference "$d/writes.json"
```

读域在第 8 个事件的下降沿读取地址 1，之后停钟。输出低四位来自第 6 个事件的来源 2，高四位来自第 4 个事件的来源 1，拼起来正是 `0xa5`。第 8 个事件写的是地址 2。在命令末尾加上 `--bit 7`，读数的写入来源只剩第 4 个事件。独立写入要求仍逐条检查。

## 从首差开始查

已有原生仿真的 `E_MISMATCH` 文本或结构化诊断时，用 `--mismatch 文件` 代替 `--path`、`--sample` 和 `--phase`。下面从 [160 的精简报告](stage-160.md)查原工程为什么还没实现“每次采样加一”：

```sh
p=experiments/stage124/ports
e=experiments/stage156
w=$(mktemp -d)
"$x" assist "$p/xumi.toml" --review "$e/review.json" --compact > "$w/base.json"
"$x" trace "$p/readout.xum" --lib "$p/sample_stage.xum" --lib "$p/activity.xum" \
  -P W=7 --sim "$e/adjustments.jsonl" --mismatch "$w/base.json" --json
```

第 2 拍沿后 `left` 期望 0，实为 127。沿前输入 127 在第 7 行接入 `readout.a.din`，随后直接写进 `readout.a.sample`。查询以本次指定的设计和激励重放，核对报告里的实际值及提供的该拍输入；不一致报 `E_STALE`。核对这些值不能替代工程快照验锁。追踪草稿时应在独立副本中提供对应的源码和参数。

## 看报告时区分三种证据

- **候选路径。** 不给激励时仍是[静态查询](stage-128-trace.md)。它能列出两个分支以及可能的写入数据，不能确定哪个分支生效。
- **实际路径。** 给出 `--sim` 或 `--events`，`scope=observed`。`query.observed` 是实测值，部分未知时显示 `value` 和 `known`。沿 `rows` 的 `parent` 和 `via` 读来源；`choices` 记录控制值和选中的分支。控制未知时标记 `unknown_control`，不选定任一支。普通算术和逻辑运算仍列相关操作数，不断言其中某个操作数是唯一原因。
- **独立要求。** 只有 `--reference` 提供具体更新要求时，`reference` 才能报告漏写或错写。命令退出 0 表示查询成功；判定电路正确仍要完整回放。查询只运行到指定时刻，校验前缀中预期的形状和宽度，但不在先前错值处中断。

`--sample N` 从 1 计数，分别对应隐式沿或显式时间事件。默认沿后；`--phase before` 观察提交前全部旧状态。隐式首复位和组合电路没有沿前样本。`clocks` 列出查询行的时钟、触发和复位动作，异步复位与触发沿分列。寄存器的 `update` 是最近的活动时刻，`latest` 是窗口内最近的有效写或复位。选择自身（含局部别名）为保持；即便前后值相同，选择新数据也算写入。对存储读口，`read` 给出实际取数时刻和地址，`writes` 按位列贡献者。读旧值不含本沿写入，读新值可含本沿写入。停钟和禁用读取不会把地址变化误计为新读。

## 怎样提供独立写入要求

[独立写入表](../experiments/stage161/writes.json)用 JSON 数组。同一路径同一拍只能出现一次。例如预取地址正确时，第 317 拍必须向 `killed` 写 0。检查 x5 写回时，参考[打包寄存器堆示例](../experiments/stage161/rv/README.md)。

```json
[{"sample":317,"path":"PipeCore32.killed","value":0,"transaction":"fetch@0x80000010"}]
```

- 默认为 `action: "write"`，`value` 为无符号位型。RAM 还要指定 `address`，可写 `mask` 指定有效位，默认整字。掩码须相同，数据只比较有效位。改为 `hold` 或 `reset` 时不填值、地址及掩码。
- `transaction` 是参考给出的标签。`owner` 可另指定沿前信号的 `path` 和预期 `value`；报告列出实测标签。只有更新匹配时，才把参考事务名附在对应的写入上。
- 状态 `matched` 表示该项符合要求；`missing_write` 表示要求写入却没有有效写，`cancelled` 表示写入被复位取消。地址、掩码、数据和来源分别报 `wrong_address`、`wrong_mask`、`wrong_value`、`wrong_owner`。未知选择或有效位无法比较时报 `unknown`；超出窗口或晚于所查相位报 `outside_history`。

实测查询从初态执行，按 [解释器快照](../src/sim/observation.rs)保留查询行和之前 `--history` 行（默认 1，范围 0～32，包括停钟行）。`--limit` 只限制展示的信号行，默认 48，上限 4,096。超过历史或展示界限请查看 `stopped`，不要把缺项解释为从未写入。仅支持源码、仿真展开后保留的信号和上游追踪，不接受导出的 IR、外部门图或锁存器。上限为第 100,000 行，按节点和信号数、位宽及两相快照估算内存；超过 128 MiB 时拒绝，不缩窄数据。静态查询仍可使用 IR 和网表映射。

## 故障与恢复

按[隔离复测](../experiments/stage161/README.md#用当前程序复验)，`f49026d8` 的调试程序核对[两项流水核故障](../experiments/stage161/rv/README.md)。第 6 拍 x5 漏写回溯到父模块第 122 行的写使能；另一例第 317 拍 `killed` 写错，导致第 318 拍丢弃后继指令。恢复后各通过 321 拍。

`9f663e72` 另接入显式事件文本诊断。双钟例把第 8 个事件的预期改为 166，差异掩码为 3，只涉及第 6 个事件的低位写入；改为同址碰撞报 `E_RAM_COLLISION`，恢复后结果与首次相同。[压机错稿](measurements/ai-edits/guard/README.md)第 3 拍保持，最近写入是第 2 拍，第四拍泄漏 9；恢复清空优先后第 3 拍写 0，四拍通过。首差由 `cba1e38d` 的精简报告提供，换成已加一的采样级后拒绝旧错值，新三拍通过。

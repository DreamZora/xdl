# 第 160 阶段：从首差开始展开源码

两个采样器共用一个模块。现在要求每次采样时加一，原电路却直接保存输入。用 `--compact` 在第一个不匹配的引脚查看源码，再换成草稿验证两处实例：

```sh
x=target/release/xumi
d=experiments/stage124/ports
e=experiments/stage156
w=$(mktemp -d)
set -- assist "$d/xumi.toml" --review "$e/review.json"
"$x" "$@" --compact --limit 1 > "$w/start.json"
"$x" "$@" --compact --baseline "$w/start.json" --history 4
"$x" "$@" --compact --baseline "$w/start.json" --replace "$d/sample_stage.xum=$e/add.xum" --full
```

1. 第一份报告只展示一个信号。查看 `review.context.first`：`adjustments` 第 2 拍沿后，`left` 应为 0、实际 127，差异掩码 `0x7f`。此时 `review.status=context`、退出 0 表示成功定位，不要求原版通过新功能的测试。
2. 第二次把信号上限恢复为精简模式默认的 64，从 `readout.left` 找到 `a.q`、寄存器 `a.sample`、输入 `a.din` 和顶层 `first`。要查另一个实例，可另加 `--path readout.b.sample`。用 `--baseline` 绑定同一份原始输入；暂缓测试等任何快照依赖改变后都须重新取报告。
3. 最后一次验证[单寄存器草稿](../experiments/stage156/add.xum)：两项测试、两处接线和 14 位状态预算都通过，`first=null`。展开 `review.diff.changes[0].paths` 可见 `readout.a.sample` 和 `readout.b.sample` 两处。命令不修改原文件。

## 从报告里还能读到什么

- **首差。** 原版按计划顺序重放到第一项失败为止，草稿取本次实际执行的第一项失败。若是输入错误等非失配诊断，查 `context.blocked`。整口未知的显式事件用 `bits=null`，不能把静态查询掩码理解为已知的错误位。没有行为失配也要检查接线、逻辑预算、未覆盖和实际执行项目。
- **来源。** 精简格式 `xumi-context-compact-v1` 的 `lines` 以文件名为键，每行是 `[行号,原文]`，行号从 1 起。草稿行号对应覆盖后的文件。按完整路径查 `signals`，`control` 标记时钟、复位、控制接线和多路选择器条件，`data` 为数据操作数。一个信号可同时出现在两者中。个别端点的 `truncated` 说明其上游不全在当前摘录内，顶层 `context.truncated` 表示达到了信号上限。
- **历史。** `history.rows` 按 `columns` 顺序记录路径、采样或事件编号、相位、候选位掩码、父行下标（从 0 起）、连接关系和显式事件的最近更新。显式指定 `--path` 可改查首差时刻的另一信号；没有首差时历史为空。沿用[静态候选](stage-128-trace.md)，停止原因见 `history.stopped`。停止的时钟不推进寄存器；可能影响输出的操作数不一定被选中。
- **范围。** `--limit` 为 1～4,096，历史深度 `--history` 为 0～32，默认 1。扩大范围时返回新范围的整份结果，可能重复之前的源码。补读同一草稿需再次提交相同的覆盖。省略 `--compact` 可取[原机器报告](stage-156-assist.md)，其上下文始终指向原设计。两种显示模式不改变草稿的测试选择和全部预算；要执行整份计划需 `--full`。
- **实例差异。** 精简差异格式为 `xumi-diff-compact-v1`。仅当连续记录除路径外的每个字段都相同时合并。按组和组内顺序展开 `paths`，每项用单个 `path` 替换 `paths`，即可还原普通差异的整组变化。来源行列、初始值、端口或类型不同均会拆开。

常驻方式使用 `xumi --session-v1`。首次请求示例：

```json
{"version":1,"top":"experiments/stage124/ports/xumi.toml","review":{"plan":"experiments/stage156/review.json","compact":true,"limit":1}}
```

补读在 `review` 中把 `limit` 改为 64，加入 `history: 4`，将上次返回的 `snapshot` 字符串作为 `baseline`。改稿用顶层 `overlays`，键为原文件绝对路径，值是新源码；省略覆盖即可撤回。

## 实际能少读多少

用[公开判据和复跑步骤](../experiments/stage160/README.md)对照 `4a0af7b5` 的普通报告和 `cba1e38d` 的两种报告。[逐项读数](../experiments/stage160/compact.csv)统计完整响应，包含 JSON 与结尾换行。普通模式先由独立回放取得出错引脚，传给 `--path`；精简模式直接找首差。以下不比较耗时或模型 token。

| 七文件流水核，20 个单点错误 | 含故障行的题数 | 响应中位数 | 各题合计 |
| --- | ---: | ---: | ---: |
| 普通报告，64 个信号 | 18/20 | 26,675.5 B | 533,759 B |
| 精简首屏，64 个信号 | 18/20 | 17,460 B | 344,739 B |
| 在同一快照上扩到 512 个信号、历史深度 4 | 20/20 | 92,497.5 B | 1,849,092 B |

首屏的中位字节数减少 34.55%。漏掉的两处分别是 `miss_x5` 和 `drop_successor`。为了查全，每题都做了一次补读；每题中位新增 290 行、重复 103.5 行，重复的原文中位 5,235 B。**不要默认把每次查询都扩到 512 个信号。** 有具体疑点时，先用实例路径改查写使能或控制来源。这里的命中指看到改坏的源码行，不等于成功修复。20 个恢复原文的草稿即使用 `--limit 1`，全量仍分别核对了全部 700 或 321 拍。

共享计数器的 98 项差异压成一组，变化数组从 44,973 B 减至 3,169 B。只改首地址复位值后，连同参数变化共 99 项压成三组，45,149 B 减至 3,782 B。两次均完整还原原始次序，测试选择、预期判定、来源和预算与普通模式一致。

[原生回归](../tests/assist_compact.rs)还覆盖测试名顺序、停钟、未知、错误参数后的恢复，以及 [N=4 的数组中间视图](../experiments/stage144/Trial.xum)。原来查 `row$gen$2` 会在读取驱动位置时崩溃，`c6fcd5fe` 按硬件与观测两段节点索引恢复了实际表达式行。[隔离验收](../experiments/stage160/isolated.py)只挂载只读工程、普通程序和基础运行库。修改暂缓激励后，旧快照报 `E_STALE`；恢复原文后，在常驻会话展开、验收和撤回，首差与原报告一致。

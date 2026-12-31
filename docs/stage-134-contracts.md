# 事务按交付记账，故障按首差重放

`xumi contracts` 直接读 Xumi 和 JSONL。在[单槽](../experiments/stage134contracts/slot.xum)中，输出受阻时继续保持原编号，同拍收发先交付旧项再接受新项。以下检查同时核对数据、编号、完成脉冲和排空时间。

```sh
xumi=target/release/xumi
d=experiments/stage134contracts
"$xumi" contracts "$d/slot.xum" --sim "$d/slot.jsonl" \
  --field data_out --order valid_in ready_in data_in data_out \
  --match valid_out zero data_out --completion pulse done --drain 2
```

[九拍输入](../experiments/stage134contracts/slot.jsonl)接受 3、7、8、9，前三笔分别在第 4、5、7 拍交付，第 9 拍复位取消编号 9。第 4、5 拍相邻触发，完成位可以连续为 1。结果是 `accepted=4`、`delivered=3`、`cancelled_ids=1`、`completions=3`。第 6、7 拍连续两拍无新增，刚好排空。把期限收紧为一拍，第 3 拍沿后仍有一笔，返回 1：

```sh
out=$(mktemp -d)
"$xumi" contracts "$d/slot.xum" --sim "$d/slot.jsonl" \
  --observe default --completion pulse done --drain 1 --capture "$out/first.json"
"$xumi" contracts "$d/slot.xum" --replay "$out/first.json"
```

重放只需前三拍，报告 `reproduced=true`，保留原来的退出码。修正期限后用完整输入再查一次。一次成功的重放只说明已复现故障。

## 选择检查

- **流接口。** 重复 `--field` 列出保持字段，`--valid`、`--ready` 默认使用 `valid_out`、`ready_out`。沿前有效且未就绪会触发保持，本沿后、两沿之间及下一沿前都要保持。复位取消交付，复位后有效位默认 0；要求立即发起新请求的接口可用 `--reset-valid 1`。只有 `reset none` 使用 `--clear PIN` 指定同步高有效清零。
- **逐笔交付。** `--order 请求有效 接收就绪 输入编号 输出编号` 只绑定同域、等宽编号，输出编号也要列入保持字段。每次看到有效响应就核对队首，不容许空队同沿直通。重复编号分别入队；相同编号背后的隐藏身份需要另给预期。未选此项时，`accepted`、`cancelled_ids` 和 `pending_ids` 为 null。
- **独立观测。** 用 `--observe 域名` 代替流接口，只查指定的预期、完成或排空规则。用 `xumi FILE --emit signature` 查域名。流接口和独立观测都可以附加以下规则。

每行提供完整的二态 `inputs`。可选 `expect` 比较沿后或事件后，`before` 比较沿前；都可以只列关心的输出。按协议、完成、排空、参考值的顺序检查同一观察点。缺字段、重名、超宽或不合法的掩码是输入错误。单次最多 100,000 行。

| 附加规则 | 需要的数据和判据 |
| --- | --- |
| `--match VALID compare\|zero\|ignore FIELD` | 可重复。每个计分点必须给出参考有效位；有效时必须比较该字段的已知值。无效时按策略比较参考值、要求归零或忽略。未纳入条件的预期仍逐项核对 |
| `--completion pulse\|sticky FIELD` | 在非复位的目标沿所在行给出 `"trigger":0` 或 1，表示独立预期的完成原因。脉冲模式在沿后反映该次触发；保持模式一旦触发就保持至复位。两种模式都检查沿前旧值与复位沿后清零 |
| `--drain N` | 在非复位的目标沿所在行给出例如 `"drain":{"credit":1,"debit":0,"premise":1}`。同一单位先扣旧余额，再加新项。旧余额不足报沿前 `balance`；有旧项、无新增且前提为真才计时，中断只清计时，复位取消余额。连续第 N 个合格沿后仍有余额才报 `drain` |
| 逐位预期 | 显式事件可写 `"expect":{"data_out":{"value":15,"known":15}}`。未知位置的数据位必须为 0。首差 `masks` 分出丢失的已知位 `lost`、新增的已知位 `gained`、双方皆知但数值不同的位 `changed`。整口 null 仅表示未完全已知 |

`trigger` 和收支来自调用方的独立判据。排空计数不自动识别电路的握手或计算单位，不能代替按实际引脚检查交付与编号。

## 选定时钟与首差

`--sim FILE` 每行一个隐式沿，首沿建立复位，之后先沿前再沿后。默认解释器；带 LLVM ORC 的构建对支持的二态单域输入可加 `--engine orc`。两种引擎使用相同的检查器，报告实际引擎。多时钟和异步断言同步释放的复位使用解释器 `--events FILE`，每行给全时钟电平。相邻电平决定目标域的有效沿，同时沿按一个事件处理。停钟时异步断言仍会取消，在本域按声明级数同步释放。

- 显式事件的流合同沿用[历史采样合同](stage-47d.md)：前一事件提供沿前观测，目标沿前必须保持非时钟输入稳定，此模式不另收 `before`。首差 `index` 是被观测的行，`row` 是确定该沿所需的最后一行，可能多一行。
- 独立 `--observe` 可在目标沿所在行提供 `before`。解释器先稳定这一行的输入，在各域共同提交前取样，因而允许输入与时钟同一事件改变。首个同步复位沿前、没有目标沿的事件、异步断言事件不接受 `before`。

`sampled`（0）只覆盖该有限轨迹。流接口必须实际发生受阻与取消；要求完成或排空时须观察到相应事件。未触发为 `uncovered`，末尾仍有保持、未交付编号或余额为 `incomplete`，均返回 3。首差 `failed` 返回 1；有效载荷、控制等关键位未知返回 `unknown`（5），保留可见掩码。输入、修订或运行错误返回 2。排空期限失配是协议反例，不是外部求解超时。

## 前缀与版本

`--capture FILE` 只在发现首差时新建文件，不覆盖。沿用 `xumi-stream-prefix-v1`，其中保存检查规则、到首差为止的输入与观测、完整刺激摘要和修订。原生检查器与编译器在同一程序中，两项身份都绑定该可执行文件。重放只使用本地明确给出的设计和依赖，重复原路径、`--lib`、`--library`、`--library-root`、`-P` 和引擎；附上完整原始 `--sim` 或 `--events` 还会复核刺激。修订改变会被拒绝。旧脚本前缀绑定历史检查器，迁移时用相同故障和完整输入重新捕获。会话的 `--replay-bundle` 与合同前缀格式不同。

[隔离验收与复测](../experiments/stage134contracts/README.md)包括两档流水、双钟同时沿、暂停与重启、未初始化 RAM、错误前缀及恢复。

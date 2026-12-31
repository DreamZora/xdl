# 27　从首差到修改后复查

[验收登记](../experiments/stage27/README.md) 在 `d3481f4`，[查询工具](../xumi_tools/assist/__init__.py) 在 `ef4c2bb`，[修补对照和逻辑库回放](../experiments/stage27/__main__.py) 在 `f7b5f50`。用支持 20b 的同一编译器复测 [12b](stage-12b.md) 与本组，[逐项记录](../experiments/stage27/results.json) 保留程序摘要、首差、各组观测和编辑效果。

**四道双故障题的公开首差仍只覆盖 5/8 处改动。** 保留首差并补查整段后，8/8 处改动各自出现在至少一个实际消除的差异的候选路径中。每次只换一个文件，八次均有剩余错误。每题两份修补一起应用后公开回放通过，切回原始版本恢复相同差异，写入临时副本后重新构建与内存修补结果相同。旧题只作回归，没有新增独立作答，也没有测得修复速度收益。

## 在工程上使用

从仓库根使用 Python 3.10+ 和 Rust release。命令输出一份 `xumi-assist-v1` JSON，便于编辑器和 AI 读取。默认只读。以下第一条查询私有状态及其影响，第二条在原始四字节帧读取题上试一次单文件修改。

```sh
cargo build --release --locked
python3 -m xumi_tools.assist examples/imports/AudioMeter.xum \
  --path AudioMeter.meter.flags.held --bit 0 --sample 4 --phase after \
  --sim examples/imports/AudioMeter.jsonl

p=experiments/round4/repair
python3 -c 'import json; from experiments.round4.repair import vectors; print(*map(json.dumps, vectors("last",False)),sep="\n")' > target/last-public.jsonl
python3 -m xumi_tools.assist "$p/sources/Readout.xum" --lib "$p/sources/Cursor.xum" \
  --lib "$p/sources/SelectByte.xum" --sim target/last-public.jsonl \
  --replace "$p/sources/Cursor.xum=$p/answers/last-plain/first/Cursor.xum"
```

第二条预期退出 1。再加 `--replace "$p/sources/Readout.xum=$p/answers/last-plain/first/Readout.xum"` 应退出 0。工具按最终检查对象决定状态，未指定修补时以原版为准。0 表示查询成功或给定预期全部匹配，1 表示仍有观测差异，2 表示诊断、运行错误或输入不合要求。始终复查 JSON 中的原始诊断和未覆盖项。

- **查对象。** `--path` 指定顶层信号或完整实例信号，`-P W=9` 等参数传给编译器。返回声明与驱动位置、特化参数、同一声明的其他实例、经过的源文件和符合调用方与库身份的逻辑绑定。使用 `--library KEY=PATH` 明确指定逻辑库。若同一文件用多个别名指向同一库，匹配结果可能有多条。原始绑定包含源位置，供复查具体写法。
- **查影响。** `upstream` 列出候选来源，`downstream` 和 `possible_outputs` 列出对应位可能影响的内部路径与顶层观测。查 D 输入在某拍的作用应选 `--phase before`。沿用 12b 的同步单钟或组合范围，经过寄存器时区分旧值和同时提交。存储读口停止，无法据此排除跨存储影响。未使用实际运行值筛选分支。
- **查整段。** `--sim` 接受带整数期望的隐式沿 JSONL。一次 V1 会话先保留原检查及结构化首错，再只传同一组输入从初态重新执行，逐项比较原始 `before` 与 `expect` 条件。核对此前的完整前缀、首差时刻与该引脚的值。没有预期的引脚不计。每个样本、相位、引脚组合计一次差异，不把多个错误位算作多个故障。
- **限制候选。** 先查各相位和引脚的第一个差异，再按不同异或掩码补充。每组用该次差异的全部位回溯。`expression_lines` 包含驱动表达式的嵌套行，`witness_bits` 的键是从 0 起的观测组编号，值为该候选涉及的位掩码。表达式的每一行不一定都参与这次运算。默认最多 12 组，每次查 192 行和相邻 1 拍，分别用 `--witnesses`、`--limit`、`--history` 调节。整段计数不受候选数限制。查看 `omitted_groups` 与 `stops` 了解未追踪的组和边界。
- **试改动。** `--replace 工程文件=草稿文件` 读取草稿并作为 V1 内存覆盖，按相同激励和预期重查。查看 `candidate` 中的 `resolved`、`remaining`、`introduced` 和 `resolved_witnesses`。仍有差异但值已改变的项另计 `changed_but_wrong`，已包含在 remaining 内。接口、延迟或交易身份改变时仍按原样本位置比较，协议含义须另查。路径查询和首差诊断始终针对原版。
- **保存反例。** 仅显式传 `--capture 新文件.json` 才在原版有首差时保存原始 V1 反例包。写入前先用 `--replay-bundle` 复查完整诊断。拒绝覆盖已有文件。包内嵌工程源码和激励，只在可信环境使用。可另用编译器 `--replay-bundle 新文件.json --verify-files` 核对磁盘版本。

## 八次真实单文件替换

输入为[第四轮](../experiments/round4/repair/README.md)的四道原始题、公开向量与 plain 首稿。共 142 个样本，851 次引脚观测，有 218 处差异。下表每行都从原始两个故障同时存在的版本开始，只应用一次替换。见证列选取原始观测组中实际因本次替换而恢复、同时其候选驱动包含修改文件、表达式行及指定信号位的一项。

| 替换文件 | 见证样本、相位与引脚 | 原差异 | 已消除 | 原位置仍错 | 新位置出错 | 修改后首差 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| Store | 3 后 strb | 8 | 6 | 2 | 0 | 27 后 strb |
| Mask | 28 后 strb | 8 | 1 | 7 | 0 | 3 后 strb |
| Join | 3 后 offer | 101 | 22 | 79 | 0 | 5 后 offer |
| Slot | 5 后 addr_out | 101 | 68 | 33 | 0 | 3 后 offer |
| Tile | 1 后 row1 | 17 | 8 | 9 | 0 | 3 后 row1 |
| Dot | 6 后 row0 | 17 | 3 | 14 | 0 | 1 后 row1 |
| Cursor | 4 后 last | 92 | 92 | 0 | 14 | 15 前 done |
| Readout | 5 前 done | 92 | 6 | 86 | 0 | 4 后 last |

先前遗漏的三项各有不同的检查依据。第 28 个写掩码样本应为 12，实得 6，异或为 `0xa`。这次查到 [Mask](../experiments/round4/repair/sources/Mask.xum) 第 6 至 7 行的整个选择式。第 6 个阵列样本在 row0 的第 16 位有差异，可以检查 [Dot](../experiments/round4/repair/sources/Dot.xum) 的扩展位。第 5 个帧读取样本在沿前的 done 上暴露 [Readout](../experiments/round4/repair/sources/Readout.xum) 未检查 ready。只修 Cursor 消除了原先所有差异，仍有 14 个新的 done 差异。

静态候选集合仍然很大。写掩码、双通道、阵列与帧读取各有 10、39、104、21 个候选信号。默认预算下双通道和阵列另有 16、3 组没有展开。单次替换能改变观测，也不能排除掩盖另一处错误或改变下游时序的可能。这里未用隐藏输入筛选候选，未复测 RTL、硬件时序、显式事件和未知值。整段重放最多接受 100,000 个样本，当前会话回包留在内存中。

## 逻辑库与反例重放

在临时副本把 [AudioMeter](../examples/imports/AudioMeter.xum) 改成 `import audio.dsp as Sd`、`import events.notices as Alarm`。两个 Channel 和私有 Clip 分别用 `import common.prims as Trial`。用三项 `--library` 选择本地声明，并交叉核对 `--emit sources` 和 V1 的五条绑定、实际库名、源码行列。10 个样本共 95 次观测相符。

`AudioMeter.audio.clip.limit.saturated` 经 Samples 的 Channel 和 Clip 到达 Trial.XNarrow，参数 W=10、N=8。`AudioMeter.meter.flags.held` 经 Alerts 的 Channel 到达私有 Flags，查第 0 位只得到 pending 第 0 位。删去传递绑定得到 `E_IMPORT`。将 Flags 的更新改为恒零后，第 4 拍沿后 pending 从期望 1 变成 0。内存替换消除 6 处差异。恢复磁盘后旧包检查报 `E_STALE`，删除临时工程后仅用嵌入的文件仍可重现相同诊断。

## 复测

本次 12b 的 11 项单测和 25 个旧故障复测通过，27 的 7 项单测、四题修补和逻辑库回放通过。新编译器摘要变化时单列，其他报告字段须一致。

```sh
python3 -m unittest discover -s experiments/stage12b -t .
python3 -m experiments.stage12b --compiler target/release/xumi --verify
python3 -m unittest discover -s experiments/stage27 -t .
python3 -m experiments.stage27 --compiler target/release/xumi --verify
```

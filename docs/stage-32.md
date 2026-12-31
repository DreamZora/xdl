# 32　按时钟事件复查多包工程的两处修改

[第 27 阶段](stage-27.md) 的工具能复查隐式单沿下的两份草稿。遇到同一总线的两位同时出错，只修好其中一位时，错误引脚数完全不变。双域工程还得知道各个寄存器最近一次在哪个事件更新。这次补了按位复查、显式事件回溯和工程快照校验。

**三个工程的八组事件中，每次只修一处都有残差，两处一起修后全部匹配，撤掉草稿后原差异重现。** 三对故障共涉及六处已知修改。新工程 SampleHub 使用同一对故障跑了六组输入。它们共用设计、故障和参考程序，不能算六道独立修复题。

[事前登记](../experiments/stage32/README.md) 在 `1a5ca0b`。先用 PipeAdd 和 Relay 开发，在 `37823be` 提交[工具](../xumi_tools/assist/events.py)及[单测](../experiments/stage32/test_events.py)后，再运行[第 31 阶段](../experiments/stage31/README.md)事先约定的双故障和 directed 参考输入。其余五组为补充验证。未用新工程的差异调整工具。[复测程序](../experiments/stage32/__main__.py) 在 `0431d85`。实验使用预置错误与已知正确草稿，评估的是候选证据和复测能力，未衡量独立作答或人工修复效率。

## 查一次事件

在仓库根使用 Python 3.11+ 和默认 release。下面查询未改动的 SampleHub，预期 83 个事件、830 项观测相符。工具的事件号从 1 起，事件 21 对应第 31 阶段从 0 起的下标 20。

```sh
cargo build --release --locked
python3 -c 'import json; from experiments.stage31.reference import cases; print(*map(json.dumps,cases()["directed"]),sep="\n")' > target/hub-directed32.jsonl
python3 -m xumi_tools.assist experiments/stage31/project/xumi.toml \
  --events target/hub-directed32.jsonl --path updated_value --event 21 --phase after \
  > target/hub-directed32.json
```

- **定位。** `--events` 接受含时钟电平和 `expect` 的 JSONL，按事件后的端口期望计数。与 `--sim` 二选一。查询 `--path` 可选 `--bit` 和 `--phase before`。before 查询该事件提交前的来源，未增加一个实测端口观测。显式事件模式只沿上游找候选。
- **查时间。** `query.active` 列出本次有动作的顶层域，`query.rows` 中寄存器的 `update` 指出上一次本地采样、复位或等待释放。首个时钟电平不产生沿。沿后取刚更新的寄存器时，其右侧表达式读取同一事件的旧值。经过实例时解析控制端口到顶层时钟和复位。复位与等待释放处停止回溯该寄存器的数据。
- **查遗漏。** `simulation.first` 复核编译器首差及此前完整前缀。`first_event_differences` 补齐同一事件的全部错误引脚。候选先按相位和引脚各取一例，再补不同的异或掩码。默认最多 12 组、每组 192 行、当前及再向前一层寄存器更新。可用 `--witnesses`、`--limit` 和 `--history` 调整。`omitted_groups` 为未展开的组数，仍参与完整计数。
- **试改动。** 沿用原命令，增加 `--baseline target/hub-directed32.json` 和可重复的 `--replace 原文件=草稿文件`。草稿只覆盖会话中的已知源码。工具验证已有工程锁，核对源文件清单及草稿内容。基线校验涵盖编译器、工作目录、工程文件、参数和激励，允许换查询位置。原工程变化可能先触发 `E_LOCK`，旧快照报 `E_STALE`。修补效果看 `candidate`，显式路径查询仍针对原版。
- **解读。** 观测按事件、相位、引脚定位。`candidate.bits` 在此基础上按位统计已消除、仍错误和新增差异。任一值为 `null` 时不推断具体错误位，相关差异记入 `unknown_observations`。原版的 `projected_unknown` 还包括双方均为 `null` 的观测。即使引脚不变、错误位数不变，错误位置也可能改变。
- **保存。** 可加 `--capture 新文件.json`，原版有差异时先在临时目录复现同一诊断，再保存嵌入源码与激励的反例，拒绝覆盖。退出 0 表示最终检查对象通过，1 表示有差异，2 表示运行或输入错误。候选通过只说明给定检查相符。

## 三对故障与复测结果

[完整归档](../experiments/stage32/results.json) 包含激励摘要、首差和同刻各项、各次修改消除及新增的错误、候选路径与命令行完整轨迹摘要。每行只计算一遍输入。A、B 列为从双故障版本出发仅恢复对应文件后**剩余的错误引脚观测次数**。

| 工程或日历 | 事件 | 首差事件与引脚 | 双错引脚次数 | 双错位次数 | 只修 A | 只修 B | 未展开组 |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| PipeAdd | 514 | 4 sum | 511 | 1022 | 511 | 511 | 0 |
| Relay | 1278 | 47 offered | 5921 | 20459 | 2013 | 5907 | 200 |
| SampleHub directed | 83 | 21 updated_value、reply_slot | 119 | 511 | 63 | 56 | 0 |
| interrupt | 169 | 12 reply_slot | 149 | 384 | 98 | 51 | 0 |
| fast_sensor | 1495 | 35 reply_slot | 3244 | 16715 | 1385 | 1859 | 104 |
| fast_host | 1495 | 15 reply_slot | 2911 | 13011 | 1453 | 1458 | 126 |
| skew | 1495 | 53 reply_slot | 2916 | 12954 | 1343 | 1573 | 60 |
| sweep | 3201 | 20 updated_value、reply_slot | 1960 | 6496 | 896 | 1064 | 69 |

**[PipeAdd](../experiments/logical_project/workspace/xumi.toml)** 的 A 为 Lower 的最低位，B 为 Upper 的进位，故障均翻转该位。穷举 256 对四位数，再送一拍排空。初次制作输入时预期早了一次更新，事件 3 仍是未知，校正为第二个上升沿首次可见。正确工程的前三次观测为 `null`。双故障在事件 4 的 sum 应为 0，实际为 17，差异位为 `0x11`。分别恢复 A 或 B 后只剩 `0x10` 或 `0x01`，各修好 511 个位，未完全恢复任何一次 sum。

**[Relay](../examples/stage8c/Relay.xum)** 的 A 为生产端序号步长从 1 改成 2，B 为接收端把上次的字计入总和。只恢复 A 后，[独立队列](../experiments/stage8c/oracle.py)在事件 65 要求 total 为 1，实际为 0。此时只有接收域动作。沿前最近更新为事件 62，沿后为事件 65。恢复 A 消掉 17354 个错误位，3105 个旧位置仍错，又有 3349 个新位置出错。若只看新增错误引脚，此处会得到 0。

**[SampleHub](../experiments/stage31/project/xumi.toml)** 的 A 为 Pack 交换输入的两个字节，B 为 Latest 把查询槽号异或 1。directed 的事件 21 同时出现 updated_value 从期望 `0xa55a` 变为 `0x5aa5` 和 reply_slot 从 3 变为 2。只恢复 A 消除数据的 56 次观测差异、448 个错误位，留下 63 次槽号差异。只恢复 B 则留下前述 56 次数据差异。六组共 7938 个事件，79380 项观测，双故障时 11299 项有差异。

## 证据边界与复跑

每次单修至少有一项原始观测恢复了一位，且其候选含相应文件、表达式行及实例信号。判定见 `matching_witness`。这只验证候选包含预置改动，路径上还有其他候选。未按实际分支筛选，反馈会使 `SampleHub.bank.tag` 同时出现事件 21 和 19。存储读口仅沿可能的写入数据继续列出结构来源，缺少地址、写使能和掩码历史。因此 `SampleHub.ingress.encoded.word` 能关联 Pack，`driver_events` 却只能给出 `[null]`，无法从此断定哪次入队导致差异。另有历史深度、释放链与行数上限等停止条件。

[实验副本](../experiments/stage32/__init__.py)在临时目录注入故障，先验证原锁拒绝修改，再为测试副本重新生成锁。对双错、两次单修及合修，另起 V1 会话和独立进程，将内存草稿的逐事件结果与临时落盘的 `--events --batch-size 79` 结果逐项比较，两者均使用同一 Rust 解释器。再从完整结果重算首差、同刻各项与差异计数。撤销后要恢复相同报告，恢复正确磁盘副本后旧报告和旧反例的 `--verify-files` 均须报过期。

本次覆盖 9730 个事件、90118 项观测。双错合计 17731 项观测差异、71552 个错误位。以上三个工程未涉及初始化镜像。镜像专项见下节。本项未验证时序约束、RTL 或硬件，未处理锁存器层次。完整会话保存在内存，最多 100000 个事件。旧归档编译器摘要变化会单列，其他字段必须一致。默认发布版 `5315edc0` 下三个阶段共 28 项单测（含镜像专项）及以下归档验证通过。

```sh
for s in stage12b stage27 stage32; do
  python3 -m unittest discover -s experiments/$s -t . || exit 1
  python3 -m experiments.$s --compiler target/release/xumi --verify || exit 1
done
```

## 工程镜像与故障回放

把 [31b 的 ROM](stage-31b.md) 交给事件查询时，旧入口能找出源码，却漏传清单中的 CODE，在 `rom.xum` 第 3 行报 `E_IMAGE`。修复后用以下命令核对五次读数，在事件 2 查看 q 的来源。

```sh
python3 -m xumi_tools.assist examples/storage/xumi.toml --compiler target/release/xumi \
  --events examples/storage/rom.jsonl --path q --event 2
```

报告的 `images` 按键给出路径与文件摘要，读端口的 `boundary` 指向声明初值的位置。这只能说明初值来源，无法证明 RAM 当前读数来自哪次写入。原版和草稿都要检查工程实际依赖及镜像作用域。只允许用 `--replace` 替换源码。镜像文件的编辑另见[编辑器](stage-31-editor.md)。[三项补充回归](../experiments/stage32/test_images.py)核对旧锁与旧快照、叶包借用父级镜像的草稿以及删除磁盘镜像后仍能重现原诊断的故障包。故障包会包含源文件和镜像内容。

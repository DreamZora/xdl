# 47d　按实际时钟检查有限事务轨迹

[验证工具](../xumi_tools/contracts/__main__.py)给同步输出做两项检查。接收方施加反压时，保持有效信号与指定字段。复位取消在途事务，输出有效必须撤销。可以额外核对请求序号、响应顺序和工程自带的数值预期。**只检查给定输入到指定时刻的观测。** `sampled` 表示本次两项前提都曾发生，受检义务在轨迹结束前完成。不表示所有输入成立，也不表示无界证明。

对应 [45c 第七项](stage-45c.md#有限验收范围)。[预登记](../experiments/stage47d/README.md) `a5375e4`，监视器 `97ff0d2`，命令和反例前缀 `1b7f67f`，真实工程 `02c4820`，未跟踪项与版本定位 `37352c7`，[结果及测试](../experiments/stage47d/results.json) `ef844f0`。复用已有 [Stream](../xumi_tools/observe/temporal.py) 的保持与取消规则、[验证工具](../xumi_tools/verify/trials.py)的输入检查和运行协议。新增域绑定、显式沿观测、可选序号核对、有限范围与首差版本复查。未改 Xumi、仿真器或硬件。

## 运行和重放

从仓库根使用 Python 3.10+。以下为实测编译器路径，普通使用可替换为自己的 release。省略 `--compiler` 时使用 `target/release/xumi`。第一条检查[原单槽](../examples/elastic/next.xum)，第二条重放已保存的[错误副本](../experiments/stage47d/Replace.xum)，第三条观察部分初始化的真实 RAM。后两条分别预期退出 1 和 5。

```sh
xumi=target/p43/default/release/xumi
d=experiments/stage47d
python3 -m xumi_tools.contracts examples/elastic/next.xum --compiler "$xumi" \
  --sim "$d/elastic.jsonl" --field data_out --order valid_in ready_in data_in data_out
python3 -m xumi_tools.contracts "$d/Replace.xum" --compiler "$xumi" \
  --replay "$d/replace.prefix.json" --sim "$d/elastic.jsonl"
python3 -m xumi_tools.contracts "$d/UnknownRead.xum" --compiler "$xumi" \
  --events "$d/partial.jsonl" --field data_out
```

归档反例要求同一可执行文件、工具实现、绑定参数与源码摘要。若本机二进制不同，先用当前版本运行相同故障并保存新的反例。抓取文件含实际刺激与输出，拒绝覆盖已有文件。重放成功仍返回原来的失败退出码，报告含 `reproduced=true`。

```sh
mkdir -p target
out=$(mktemp -d "$PWD/target/stream.XXXXXX")
python3 -m xumi_tools.contracts "$d/Replace.xum" --compiler "$xumi" \
  --sim "$d/elastic.jsonl" --field data_out --order valid_in ready_in data_in data_out \
  --capture "$out/bad.json"
python3 -m xumi_tools.contracts "$d/Replace.xum" --compiler "$xumi" --replay "$out/bad.json"
```

`--replay` 只运行本地命令行指定的编译器和设计。它从文件读取合同和前缀，重新仿真，逐项比较实际观测、首差和运行身份。可再传入原完整刺激以复核语义摘要。使用同样的相对路径和 `--lib`、`--library`、`-P` 选项。工具在仿真前后复核源码清单、签名和程序文件。摘要用于发现输入变化，不提供来源认证。

## 检查合同

* `--valid` 默认 `valid_out`，`--ready` 默认 `ready_out`。前者是寄存响应的有效输出，后者是消费方就绪输入。重复 `--field` 指定要保持的输出，包括序号和旁带。由有效输出的签名选择时钟域，所有相关握手和载荷端口必须同域。只接受上升或下降单沿，不猜测电平、双沿或隐含跨域关系。
* `--sim` 按隐式单域时钟取沿前与沿后。首个沿必须复位，只查该沿之后。`--events` 从相邻时钟电平找出目标沿，第一行不计沿。除异步复位优先的事件外，沿前取上个事件的真实输出，要求非时钟输入已稳定。没有这个依据则拒绝。两钟同时变化按一次事件解释。两次选定边沿之间的显式观测也检查已成立的保持义务。
* 有效且未就绪、未复位的沿前观测触发 `hold`。检查同一沿后、其间各次观测和下一个沿前，直至交付或取消。按受阻的边沿次数计数。同步复位保留沿前旧值，该沿不交付，沿后有效必须为零。普通同步清零输入仅在声明 `reset none` 时用 `--clear rst` 显式绑定，高有效。异步复位按声明极性在断言事件立即检查，包括停钟，按本域有效边沿统计释放级数。
* `cancel` 按复位时已有可见响应或已跟踪在途请求的次数计数。初始复位不会制造覆盖。`reset_checks` 另计有效必须为零的观测。可选 `--order 请求有效 接收就绪 输入序号 输出序号` 跟踪同域、按序、一进一出且无组合直通的接口。沿前先交付旧项，再接收新项。每次响应有效就核对队首，包括等待与首个可见沿后。复位清除全部未交付标识，重现旧响应会报错。相同标识无法区分，输入数据变换本身仍需独立预期。未启用时只检查外部响应，`accepted`、`cancelled_ids`、`pending_ids` 为 null。
* 每行 JSON 必须给齐已知的 `inputs`，可选 `expect` 逐引脚检查沿后或事件后，隐式模式从第二拍起可选 `before`。允许只给部分输出预期。先按协议检查，再核对该点的预期。未提供预期时，协议不能发现所有数值错误、遗漏的计算或内部错拍。未跟踪的端口不能算已检查。
* 记录 `binding`、`phases` 和 `counts`。编号从 1 开始，`first.index` 指实测输出所在行，`first.row` 指复现该检查所需的最后一行。显式沿前检查可能需要下一行才知道出现了沿。`bound` 是检查到的输入行与选定域边沿数，`simulated` 是实际仿真的行数。首差时只保存所需前缀。`missing` 列出截至当时未触发的属性。最多 100,000 行，尚未提供长期常驻流式检查。

| 状态 | 退出码 | 解读 |
| --- | ---: | --- |
| sampled | 0 | 本轨迹中两项前提都已观察、没有首差和遗留义务 |
| failed | 1 | 协议、序号或参考输出失配，保存首差引脚、期望、实际、相位与输入 |
| error | 2 | 非法输入、域绑定错误、快照过期或外部运行失败 |
| uncovered / incomplete | 3 | 某项前提未触发，或到末行仍受阻、仍有跟踪中的未结项 |
| timeout | 4 | 外部命令超时 |
| unknown | 5 | 关键控制或有效载荷出现未知值，保留逐位掩码 |

## 实测

固定默认编译器 SHA-256 前缀 `bee3e368`，实际引擎为解释器。22 组包含 4 组正常覆盖、11 组可复现失配、5 组前提缺失、1 组末尾未完和 1 组未知载荷。失配和未知共 12 个反例均在新进程用原修订的有限前缀复现。另有 11 项拒绝，涵盖主源码、子模块、参数、检查器、编译器、刺激、摘要、重新计算摘要后的错误首差、文件覆盖、跨域错绑和不稳定的沿前输入。

| 工程 | 输入行 / 目标沿 | 受阻沿 | 取消次数 | 交付 / 取消的已跟踪项 |
| --- | ---: | ---: | ---: | --- |
| [Elastic](stage-25.md)，上升沿 | 8 / 8 | 2 | 1 | 2 / 1 |
| [41b](stage-41bind.md) 三级，上升沿 | 8,754 / 4,377 | 1,375 | 15 | 2,767 / 39 |
| 41b 四级，上升沿 | 8,754 / 4,377 | 1,375 | 15 | 2,758 / 48 |
| [Relay](stage-8c.md) 目的域，下降沿 | 1,278 / 250 | 61 | 2 | 37 / 未跟踪跨域序号 |

单槽在第 3 拍沿后可分别检出有效丢失和数据 17 变为 22，在第 6 拍沿后检出取消泄漏。仅取消、仅等待、两者皆无三组分别标出未覆盖项。第 3 拍截断保留未完成的等待。41b 两档只取最初的 436 个事件，均实际交付 213 次，但没有受阻或取消，结果均为 `uncovered`。

41b 每档独立按 2,806 个已接收请求核对。标签错拍在第 8 / 10 个事件沿后检出。外部输出故意在受阻时翻转，在第 445 个事件的沿前值触发，第 446 个事件沿后首差。复位泄漏在第 506 / 526 个事件沿后检出。原工程内部乘积在停顿时错误更新，外部输出仍能保持，直到第 462 / 464 个事件才出现 4 变 11，归为 `reference`。这是保留独立算术预期的原因。Relay 另验目的钟与源钟同沿及低有效异步复位，不把 1,278 个事件视为同样多的交付机会。

**初值与证据边界。** 数据输入为二态，初始寄存器由真实复位建立，未初始化 RAM 不补零。显式事件按 `--known-bits` 读取，关键引脚未知就停止。八位 RAM 首次只写低四位，第 6 个事件读有效时已知掩码和数值均为 15，不能说整字等于 15。无效载荷的未知另行累计。隐式模式的未初始化读取可被编译器先拒绝，需用显式事件取得掩码。此检查不能取消 [42a](stage-42four.md) 的综合差异记录。未覆盖任意输入 X/Z、器件时间、跨域物理可靠性、无限等待活性或任意轨迹。有限步 SAT 仍用 [25](stage-25.md) 的独立入口，未新增证明。

## 复核

```sh
python3 -m unittest discover -s experiments/stage47d -t .
python3 -m experiments.stage47d --compiler "$xumi" --json target/stream47.json
```

[完整脚本](../experiments/stage47d/__main__.py)在临时副本生成正常与故障工程，逐次调用相同的公开命令。不同构建摘要会改变首差前缀版本。核对新结果时请分开比较运行身份、首差坐标与触发计数。

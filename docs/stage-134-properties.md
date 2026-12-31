# 用 xumi properties 核对每笔交付

“有请求就要在三拍内响应”和“每个编号都要按序交付”需要两种不同的检查。[双槽派工器](../experiments/stage118/cases/dispatch.xum)先后接受 3 和 9。若首次交付后误清两槽，交付 3 的一拍能同时满足两次响应期限，只有队列检查会发现少了 9。

```sh
x=target/release/xumi
d=experiments/stage118
"$x" properties "$d/cases/dispatch.xum" --sim "$d/tickets.jsonl" \
  --ordered issue_id retire_id --accept accepted --deliver retired \
  --within 3 --cancel clear --probe dispatch.count
```

[六拍输入](../experiments/stage118/tickets.jsonl)得到 `accepted=2`、`delivered=2`、`pending=[]`，内部占用数在沿后是 0、1、2、1、0、0。将 `--within 3` 改成 `--within 1`，第 3 拍沿前会报 `expected=3, actual=null`，即期限已到却没有交付。这时应先核对消费者何时承诺就绪。

## 选规则和采样点

一条命令选择一个规则。操作数是顶层数据引脚，布尔条件用一位引脚。多个 `--trigger`、`--accept` 或 `--deliver` 条件分别取与；`--trigger` 每个引脚重复写一次选项，后两者在选项后连续列出引脚。

| 需要核对 | 例子 | 判断时机 |
| --- | --- | --- |
| 同拍断言 | `--assert retired --trigger offered --trigger grant` | 所有触发条件为 1 时检查 `retired=1`；用 `--equals N` 指定位宽内的无符号位型 |
| 固定延迟 | `--past code pixel --cycles 2 --trigger good` | 分别保存每次有效读数，两拍后比较。若没有触发条件，则只在有完整历史的拍比较，末尾历史不算未决 |
| 反压稳定 | `--stable offered grant retire_id` | 停顿后的下一拍，仍须有效且保持所列所有字段，包括恢复就绪的那一拍 |
| 响应期限 | `--response retired --trigger accepted --within 3` | 从下一拍开始，至第 3 个后继沿，任一响应可同时清除此前所有请求；`--enable` 变低时清除请求并抑制新触发 |
| 顺序与守恒 | `--ordered issue_id retire_id --accept accepted --deliver retired` | 先交付队首再接收，不允许空队同沿直通。相同编号也逐笔计数；可加 `--within N`，省略时未排空只算未决 |
| 覆盖 | `--cover accepted retired` | 报告同时为 1 的次数和首次拍号，不代替断言 |

`--sim FILE` 用单上升沿、同步高复位的输入。首拍复位，默认名 `rst`，可用 `--reset PIN` 修改。每行只含 `{"inputs":{...}}`，填全除时钟外的所有输入，值为非负整数。文件名 `-` 表示标准输入。默认解释器；带 LLVM ORC 的构建可用 `--engine orc` 检查其支持的二态设计。引擎不支持时返回错误，不切换执行方式。

检查器按沿前观测，首行编号为 1。复位或 `--cancel BIT` 为高时取消未决项并跳过该拍。`--cancel` 是额外的数据位，只用于断言、过去值、稳定和顺序；不要再次传入复位脚。非复位、非取消时，`--pause BIT` 为高会保留历史并暂停计时。`--assume BIT` 要求每个检查拍该位为高，违反时单列 `assumption_failure`，仍会检查断言。假设和暂停仅用于仿真。

## 发送与接收不在同一时钟

```sh
h=experiments/stage134properties/hold
"$x" properties "$h/tickets.xum" --events "$h/tickets.jsonl" \
  --domain issue --deliver-domain claim --ordered ticket receipt \
  --accept push space --deliver valid take
```

`--events` 每行还要给所有时钟电平，首行建立基准。用 `xumi FILE --emit signature` 查域名。第一组条件只在发送域有效沿评估，第二组只在交付域有效沿评估；省略 `--deliver-domain` 表示同域。用本行输入求稳，所有寄存器共同提交前采样。两个时钟同时有沿仍先处理旧项；交付时钟停走时不消耗交付期限。域复位及同步释放自动处理，任一端实际断言复位会取消整条受监测的事务队列。单侧重启需要保留在途项的协议应另给独立预期。

[65 行双钟轨迹](../experiments/stage134properties/hold/README.md)接受 9 笔、交付 7 笔、取消 2 笔。重复交付故障的首差分别在第 24、60 行。事件模式的 `first.sample` 和 `trace.event` 都是输入行号，不是某个域的沿数。轨迹包含源位置、同时动作的域和最近一次更新；驱动候选不代表该信号的实测值。

## 内部观测、求解与复现

`--probe TOP.PATH` 可重复，保留逻辑实例路径、源位置和每行的沿前、沿后值。支持生成坐标，例如 `position_log.readers.item[1]`。探针只加入独立的仿真计划，不增加硬件引脚。隐式首拍没有沿前值；显式事件中未完全已知的信号为 null。需要逐位核对时用[合同的已知位预期](stage-134-contracts.md)。如需独立对照，在 `--sim` 探针命令中显式添加 `--iverilog PATH --vvp PATH`。程序按同一构建的映射生成测试台，逐相位比较所有公开引脚和内部探针，完全相符后才报告 `probes.engine=iverilog`。

```sh
"$x" properties "$d/cases/pixel_delay.xum" --past code pixel --cycles 2 \
  --trigger good --cancel clear --formal sv --depth 8 --yosys "$(command -v yosys)"

# 故意提出过强的同拍要求，两次均应返回 1。
out=$(mktemp -d)
"$x" properties "$d/cases/dispatch.xum" --assert retired --trigger accepted \
  --formal gates --yosys "$(command -v yosys)" --capture "$out/first.jsonl"
"$x" properties "$d/cases/dispatch.xum" --assert retired --trigger accepted \
  --sim "$out/first.jsonl" --probe dispatch.count
```

`--assert`、`--past`、`--stable`、`--response` 可用 `--emit-monitor` 向标准输出写出独立 Verilog 检查器，或用 `--formal sv|v|rtlil|gates` 调用显式提供的 Yosys。限单上升沿、同步高复位、可复位二态、无锁存及存储的设计。先从复位起点查触发、判定机会和违反条件，默认深度 8。再从任意二态初值走完整个历史窗口，仅检查窗口末端。复位出发的反例必须由解释器重放到同一首差。

- 退出 0：`sampled`、`covered`、`observed` 只指当前输入。形式检查有触发和判定且在深度内无反例时，任意窗口也无反例才报 `proved`，否则为 `bounded`。
- 退出 1：`counterexample` 或 `assumption_failed`。如需重放，用 `--capture FILE` 新建首差输入前缀，再传给 `--sim` 或 `--events`。这是可在修改后重新使用的普通 JSONL；若需要绑定版本和规则的故障包，用 [xumi contracts](stage-134-contracts.md#前缀与版本)。
- 退出 3：`not_triggered` 未触发、`unobserved` 有触发但没有实际判定、`pending` 轨迹末尾仍有未决项。
- 退出 2 为输入或工具错误；4 为超时；5 为未知位影响判定或求解没有明确结论。

从[原工具](stage-118.md)迁移时直接使用 `xumi properties`，去掉 `--compiler`。参数、库和镜像仍用 `-P`、`--lib`、`--library`、`--library-root`、`--image` 显式传入。原生入口和历史 JSONL 共用输入合同；[隔离复测](../experiments/stage134properties/README.md)另列四种求解格式、反例恢复及 ORC 的实际结果。

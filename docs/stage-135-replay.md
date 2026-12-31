# 映射网表与写入落地的原生回放

两条数据通道的输入、输出和复位值一起调换后，10 个事件的顶层读数都不变。对同一份 Yosys 网表运行 `xumi replay`，结果为 `functional_replay: passed`、`pins.status: failed`，还会列出接错的 4 对端点。查故障时先看这两个字段，再看首次失配的事件和信号。只检查独立预期能观察到的行为，不能证明等价或时序。

## 检查现有网表

沿用[第 60 阶段的合同](stage-60.md#回放约定)与 JSONL 激励。使用可信的网表、模型和外部程序。下例从仓库根构建[带标签的两级流水线](../examples/stage58/Tagged.xum)；已拿到网表时直接用最后一条命令。Linux 进程监督需要 procfs。

```sh
exe=target/release/xumi
case_dir=experiments/stage135replay
work=$(mktemp -d)
"$exe" examples/stage58/Tagged.xum --extension examples/stage58/local \
  --device lab --emit v -o "$work/bound.v"
cp examples/stage58/local/LabTagged.v "$work/"
(cd "$work" && yosys -qp 'read_verilog -lib LabTagged.v; read_verilog bound.v; hierarchy -check -top Tagged; proc; flatten; delete t:$scopeinfo; check -assert; write_json mapped.json')
"$exe" replay "$case_dir/contract.json" --netlist "$work/mapped.json" \
  --vectors "$case_dir/events.jsonl" --model-root "$work" \
  --yosys "$(command -v yosys)" --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)"
```

- [合同](../experiments/stage135replay/contract.json)声明全部端口、实际单元清单和指定的直连线。总线位置从最低位的 0 开始。重复覆盖同一对位、越界、缺脚都拒绝；两脚同为常量不能证明相连。省略检查写 `links: []`，报告为 `not_run`。
- [事件](../experiments/stage135replay/events.jsonl)从 1 开始，每行给出完整输入，允许多个时钟同时变化。初始时钟电平必须非活动，有效沿前先稳定数据。前 `warmup` 行不写预期，之后必须给出每个输出，且每个时钟都要有受检有效沿。输出可为非负整数、全未知的 `null` 或等宽的 `01xz` 位串；未知位也要精确匹配。每 20 ns 同时更新一次输入，更新后 10 ns 观察。这是测试台的数字采样间隔。
- 只有合同含 `model` 时才传 `--model-root`。在快照中预处理声明的源、宏和已登记的字面量包含文件，Yosys 与 Icarus 读取同一份模型。回放前先检查原网表的驱动，再核对参数展开后的模型接口，包括未使用的端口。使用 Verilog-2005，拒绝未解析的黑盒。
- `--receipt FILE` 可核对独立构建方提供的 JSON 对象，字段 `contract`、`netlist`、`vectors` 分别是三个输入文件原始字节的 SHA-256。成功为 `binding: checked`，未指定则为 `unchecked`。报告保留输入、模型、三个工具的可执行文件摘要及版本。每个外部进程限时 180 秒。

返回 0 表示所选检查通过。数字差异或引脚不符返回 1，并输出 JSON；`mismatches` 按失配事件数计，`first` 给出事件号、端口、预期和实际位串。同一事件多个输出不符时按合同中的声明顺序报告。输入不完整、摘要变化、工具失败或观测截断返回 2，诊断前缀为 `E_REPLAY`。

## 从接受验证到实际写沿

```sh
target/release/xumi replay writes experiments/stage135replay/writes.json
```

此命令只读一份 JSON，无需 EDA。把[写引脚观测](../experiments/stage135mapping/probe.v)按逻辑位序和有效高极性记录在 `observed`，独立的协议接受记录放在 `accepted`。每份文件核对一个逻辑写端口。接受条件、复位取消及地址换算由工程指定，不从最终读回推测。

- `edges` 严格递增，列出所有有效沿的事件号，含复位沿。`latency` 是接受到落地相隔的**有效沿数**。`depth` 限定地址，`width` 限定数据与掩码。整字写按 `[事件号, 地址, 数据]` 记录，接受与观测各自每沿最多一条。
- [掩码例](../experiments/stage135replay/writes.json)增加 `sampled_edges`，必须逐项覆盖 `edges`，即使空闲沿也不能省。记录增加第 4 项有效位掩码。零掩码占用请求序号但不应更新硬件。同一沿可落地多个不重叠片段。事件 8 接受的高四位写在第 15 个事件落地；删掉第一个片段会报告 `kind: mask`、`sequence: 2`、`accepted_at: 8`、`missing: 64`。
- `matched` 返回 0。多写、漏写、重复片段、错地址、错掩码和错数据返回 1，报告首个差异及受影响的有效沿数。若硬件会合并多笔写入，掩码合同设 `merged: true`，按实际片段列出 `coverage`，结果为 `incomplete`，仍返回 1。缺观测日历、非法记录或未排到落地沿返回 2。

[隔离复测](../experiments/stage135replay/README.md)使用 Yosys 0.52 和 Icarus 12.0。流水线核对 5 个上升沿、7 对引脚，含复位前未知值、同步复位和使能停顿。改错预期检出第 8 个事件的 `tag_q`，改模型并更新合同中的摘要后仍能发现新增的未用输出。双钟测试让 65 位寄存器的上升沿和另一寄存器的下降沿同时发生；写入测试另查 4,097 位掩码。

# 第 126、130 阶段：核对接线来源，生成位段布局

两路相同的接口可以通过类型检查，却把数据或回执送到错误的通道。用 `xumi wiring check` 指定**哪一路应当接到哪里**，不用从待检查的电路反推意图。

## 同时查数据和回执

[命令队列](../experiments/stage125/public/queue/typed/queue.xum)把带符号增量和操作码组成的 `Job` 传给泛型槽，反向接收 `Receipt`。将[两组连接](../experiments/stage126wiring/queue.json)写成独立的 JSON 合同：

```json
{"top":"queue","links":{"queue":[["src","stage.src"],["stage.dst","dst"]]}}
```

```sh
d=experiments/stage125/public/queue/typed
target/release/xumi wiring check experiments/stage126wiring/queue.json \
  "$d/queue.xum" --lib "$d/slot.xum"
```

默认参数下，报告的 `checked` 有六个接收端。第一组检查 `stage.src.data` 的 10 位载荷和 `stage.src.valid`，还倒查 `src.status` 的 4 位回执来自 `stage.src.status`。两端字段须同名、方向相反，比较实际数据类型、位宽及具名布局。接口名和字段声明顺序不必相同。字段用编译器给出的路径解析，不从下划线猜分组。可用 `u[1].a` 这样的[展开坐标](../experiments/stage106/pipeline.json)。

`links` 的键是发起连接的实例路径，每对按前向数据流书写。两端可以是本模块接口或直接子实例的接口。先检查各组的端点是否合法，再按组内接收端核对驱动。把[双通道工程](../experiments/stage106/ports/pair.xum)第 11 行的 `left.data` 改成 `right.data`，原工程仍可编译。运行：

```sh
d=experiments/stage106/ports
f=experiments/stage91/composition/fixture
target/release/xumi wiring check "$d/pair.json" "$d/pair.xum" \
  --library-root "$f/blocks" --library-root "$f/storage"
```

检查从 `pair.x.a.data` 的实参追到 `pair.left_word`，报出 `pair.xum:11:31-35`，列明预期的左路与实际的右路。只改反向就绪，则在 `pair.xum:17:30-37` 检出。修改有误时退出 1，标准错误给出 `E_WIRING`，不输出部分报告；编译失败保留原诊断。改回原接线后，用相同输入重跑即可恢复。

## 何时用逐项检查

- 要固定中间量名称，在 [`checks`](stage-92-wiring.md) 中直接写引用。要允许增加或改名局部 `let`，在表达式外包一层 `origin`，例如 [`["origin", ["|", "west.ack", "ack_all"]]`](../experiments/stage106/inspection.json)。报告中的 `references` 是直接引用，`through` 逐条保留中间绑定的位置与引用。`links` 默认按此方式追查，遇到寄存器或子实例输出即停止。
- 用 `input` 核对顶层输入或子实例的实际输入，用 `output` 查输出端口和调用方接线，用 `drive`、`bind`、`next` 分别查输出、局部绑定和寄存器的驱动树。表达式保留操作数顺序。`instances` 指定预期特化，`complete` 要求列齐相应实例的全部端口，包括时钟与复位。同一接收端只能指定一次。完整写法见[视频合同](../experiments/stage12d/video.json)。
- `links` 校对的是当前两端。若两边一起改了编码，或错误在未声明的逻辑里，检查仍可能通过。外部编码、时序及事务次序需另用独立预期核对。

## 按低位到高位生成无状态模块

```sh
target/release/xumi wiring layout experiments/stage12d/video.json Pixel > target/Layout_Pixel.xum
target/release/xumi target/Layout_Pixel.xum --emit sv
```

[位段表](stage-12d.md#怎样写独立合同)给出 `width`（1 至 4,096）和按顺序排列的 `[字段名, 起始位, 位宽]`。保留位也要命名，重名、重叠、空洞、越界都报错。普通 Xumi 模块 `Layout_Pixel` 将 `value_*` 拼为 `packed_word`，从独立的 `raw_word` 拆出 `read_*`。例如 `x` 占第 10 至 8 位，`mask_x` 是整字宽度的常量 `0x700`。检查已有电路时可用 `["field","Pixel.x","stage.data_out"]` 和 `["mask","Pixel.x"]`，连同容器宽度一起核对。

## 从旧工具切换

将 `python3 -m xumi_tools wiring` 换成 `xumi wiring`，去掉 `--compiler`。继续传入原合同和工程，支持重复的 `--lib`、`--library KEY=FILE`、`--library-root`、`-P`、`--image`。同一次构建产生 IR 和 RTL 映射，检查源码、接口字段、引用、调用引脚及源区间；输出前将实际源码和库清单与编译快照逐份对照。成功后每条超出验证覆盖的提示只输出一次。另存 RTL 的核验仍用 [`--verify-map`](stage-rtl-map.md)。

[隔离回放](../experiments/stage126wiring/README.md)将七份合同的 77 个检查项及完整 JSON 报告与旧入口逐项对照。四份布局生成的源码逐字节相同，159 组独立向量全部通过。用 Yosys 0.52 分别综合四种输出，16 份布局均为直接接线和常量，未增加逻辑单元。[命令回归](../tests/wiring_cli.rs)另查 129 位掩码、漏项、具名载荷与反向回执的同型错接；[驱动回归](../src/commands/wiring/check.rs)查 600 层别名、寄存器边界和被改写的中间映射。

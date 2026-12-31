# 第 126、130 阶段：从外部字段表和编码表生成 Xumi

有既定的字格式、引脚名或操作码时，直接用 `xumi records` 和 `xumi enums` 生成普通 Xumi。命令只读取显式输入。若两个模块都用[具名接口](stage-125.md)，优先用语言内的 `connect`，不必另外维护引脚表。这两个命令不向模块注入声明。

## 查位序并独立验证打包和解包

从仓库根运行。用新目录接收结果，避免 shell 在检查前清空原稿。

```sh
x=target/release/xumi
d=experiments/stage130records
w=$(mktemp -d)
"$x" records export "$d/fields.json" > "$w/fields.json"
"$x" records codec "$d/fields.json" Pair > "$w/pair.xum"
"$x" "$w/pair.xum" --emit signature
"$x" "$w/pair.xum" --sim "$d/pair.jsonl"
```

[字段表](../experiments/stage130records/fields.json)逐行写 `[name, low, type, count?]`。每条记录从第 0 位向高位连续排列，宽度 1～4096 位，最多嵌套 64 层。叶类型为 `bit`、`uint[W]`、`sint[W]`；也能引用表内其他记录。重复 1～4096 次，显式写 1 仍带下标。重复键、递归、空洞、重叠、展平后同名均拒绝。

`export` 的 `xumi-records-v1` 列出字段路径、端口后缀、类型、两端位号、各层声明来源和接口方向。例中 `lane[1].delta` 在第 6～4 位，对应 `lane_1_delta`。首个[向量](../experiments/stage130records/pair.jsonl)的打包输入产生 75，独立的原始字 422 解出第二路位型 2。位型 6 在 `sint[3]` 中表示 −2。有效位 `bit` 与标记 `uint[1]` 宽度相同，签名不同。

`codec` 生成组合模块 `Layout_Pair`。`value_*` 打包到 `packed_word`，`read_*` 从 `raw_word` 读，`mask_*` 给出整字中的掩码。不增加状态或拍数。仅有一个 `bit` 时整字为 `bit`；其他整字都是 `uint`，包括只有一个 `sint[1]` 的情况。

## 在输出顶层前检查连接

[计划](../experiments/stage130records/display.json)把 `mem.send` 的逻辑字段 `value` 绑定到 `mem.q`，把接收侧绑定到 `stage.value`。[模板](../experiments/stage130records/display.xum.in)中的 `{{stage}}` 只接收该实例的具名输入。时钟、复位和其他接线仍写在 Xumi 中。沿用上面的变量：

```sh
s=examples/storage
set -- --intent "$d/display.intent.json" --lib "$s/rom.xum" --image "CODE=$s/rom.hex"
"$x" records connect "$d/fields.json" "$d/display.json" "$d/display.xum.in" \
  "$@" --library "demo.words=$d/lib/demo/words.xum" > "$w/display.xum"
"$x" records check "$d/fields.json" "$d/display.json" "$w/display.xum" \
  "$@" --library-root "$d/lib" > "$w/checked.json"
"$x" "$w/display.xum" --library-root "$d/lib" --lib "$s/rom.xum" \
  --image "CODE=$s/rom.hex" --events "$s/rom.jsonl"
```

五次读数应为 10、165、255、0、165。去掉绑定或镜像，`connect` 分别报 `E_IMPORT` 或 `E_IMAGE`，标准输出为空。也可用 `-P NAME=VALUE` 传特化参数。相对路径导入按模板位置解析；若生成文件要移动，改用显式逻辑库绑定，或在最终位置再做 `check`。

- 计划面向同一顶层的直接子实例。每个视图写明接口、左或右侧、实际特化名及完整的字段到引脚映射。`forward` 从左向右，可选的 `reverse` 从右向左。两者各自从第 0 位计数。见[双向串口计划](../experiments/stage47b/RoundRobinTx.json)。
- `--intent` 是[独立接线表](../experiments/stage130records/display.intent.json)。每个生成输入都要写明路径、位宽与直接来源。其余规则也会用 `xumi wiring` 的检查器核对。两张表若一起写错，仍需独立行为预期发现。
- `connect` 在内存中展开并检查，`check` 直接读手写或生成好的顶层。两者从同一次编译取得签名、IR 与 RTL 映射，核对实际特化、角色、类型、方向和驱动表达式。不能拿复位冒充数据，也不能把具名记录当同宽的裸字。旧工具只查物理 `type` 时，会接受两端都是 `Pair` 却在表中声明 `uint[4]` 的连接；现在还查 `layout`，见[反例](../tests/native_records.rs)。
- `check` 的 `xumi-connections-v1` 保留字段、声明和连接来源以及输入摘要。`members` 按目标引脚查询，`checked` 按完整实例路径查询。错误以 `E_RECORD` 开头，失败不交付部分产物。

## 从操作码生成译码器并核对来源

```sh
spec=experiments/stage47c/QueueOp.json
"$x" enums "$spec" --compact > "$w/QueueOp.xum"
"$x" enums "$spec" --compact --map > "$w/QueueOp.map"
"$x" enums "$spec" --compact --check "$w/QueueOp.xum" "$w/QueueOp.map"
"$x" experiments/stage47c/QueueMeter.xum --lib "$w/QueueOp.xum" --emit netmap > "$w/queues.json"
```

[队列表](../experiments/stage47c/QueueOp.json)把 0、3、5 留作非法码。输出 `invalid=1`，`value` 取 `Hold` 分支的 0。表中必须给出 `invalid` 策略，用 `as` 引用成员或用 `value` 给常量。合法成员必须各覆盖一次。重码、漏写和重复覆盖分别报 `E_ENCODING`、`E_MISSING` 和 `E_OVERLAP`，附 JSON 指针。版本 1 的 UTF-8 表不超过 65,536 字节，1～64 个成员，输入、结果各 1～64 位；[完整格式](stage-47c.md#使用方法)不变。

默认保留逐分支译码。三次调用都加 `--compact` 才能生成并复核同一紧凑版。紧凑版可省略回退值相同的选择项，在缺口更少时直接判断非法码，等宽且合法码原样返回时可直通。两版在已知二态输入下比较，不据此替换含未知位的验证。

`--map` 生成 `xumi.enum.v1`，`lines` 按 Xumi 行号列出声明指针。紧凑版中 `Peek`、`Hold` 折叠到第 10 行的回退常量。`--check` 逐字节核对源码与映射，成功无输出；篡改源码报 `E_STALE_SOURCE`，改写映射或只改声明的尾部空白也会使旧映射报 `E_STALE_MAP`。追溯到硬件时先把 `xumi_sha256` 与 `netmap.sources` 的实际文件对应，再由信号源行查 `lines`。

## 迁移与复测

将原 `python3 -m xumi_tools.records`、`python3 -m xumi_tools.enums` 换成 `xumi records`、`xumi enums`。去掉旧的 `--compiler`，原生入口使用自身编译器。旧表、计划、模板和映射可直接使用，不必先运行脚本。

在 `dd00fa05` 的默认 release 构建上按[隔离复测](../experiments/stage130records/README.md)检查，进程只能访问程序、显式输入和基础系统库。五个布局通过 29 组独立预期。AxiLoop、RoundRobinTx 和 Mac2 的 30 个输入共验 8,269 拍，分别拒绝同宽地址与数据、两路队列数据及乘加器来源错接。关闭源码注释后，各工程生成顶层与手写版的 SV、V、字级和门级 RTLIL 逐字节一致。ROM 另验五次显式事件。两版译码器各穷举 12 个物理码；每版音频调用者 2,055 拍、队列调用者 437 拍。上述回放使用解释器。

宿主另与旧工具对照：三份顶层生成源码逐字节相同，手写和生成版共六份接线报告的 JSON 内容一致。11 张编码表的两版源码与映射共 44 件逐字节相同。历史硬件代价见[记录](stage-47b.md#验证与限制)和[译码器](stage-47c.md#两种工程与成本)各自修订。

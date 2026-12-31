# 47b　共享字段布局和双向接口

[记录工具](../xumi_tools/records/)把布局、接口方向和实例引脚分开描述。一个项目可以复用多个工程共用的记录，只为自己的模块写引脚映射。工具生成普通 Xumi，可以直接阅读、修改、编译和复查。语言和编译器没有新增记录类型。

## 先用一个接口

以下示例从仓库根运行，使用 Python 3.10+ 和已构建的编译器。先查[公开声明](../experiments/stage47b/records.json)，再生成像素打包模块与串口顶层。生成连接前会先编译临时文件，通过检查才写标准输出。重定向应使用新文件，避免 shell 预先清空原稿。

```sh
d=experiments/stage47b
mkdir -p target/records
python3 -m xumi_tools.records export "$d/records.json" >target/records/fields.json
python3 -m xumi_tools.records codec "$d/records.json" Pixel >target/records/Pixel.xum

set -- --compiler target/release/xumi --intent "$d/RoundRobinTx.intent.json" \
  --lib examples/round_robin/Grant.xum --lib examples/fifo2/next.xum --lib examples/uart/UartTx.xum
python3 -m xumi_tools.records connect "$d/records.json" "$d/RoundRobinTx.json" \
  experiments/stage21/templates/RoundRobinTx.xum.in "$@" >target/records/RoundRobinTx.xum
python3 -m xumi_tools.records check "$d/records.json" "$d/RoundRobinTx.json" \
  target/records/RoundRobinTx.xum "$@" >target/records/checked.json
```

### 位序和类型

- 记录有总宽度和有序行 `[name, low, type, count?]`。起点相对所属记录，从 0 向高位连续排布。类型是 `bit`、`uint[W]` 或同文件记录名。重复项按下标递增放到更高位，显式写 1 也保留 `[0]`。必须显式保留空位。总宽 1～4096 位，最多嵌套 64 层。递归、类型未知、重复、重叠、空洞和展平重名会报错。
- `Pixel` 低八位是强度，接下来是两个 `Position`，最高位是 `last`。`axis[1].pos` 位于 13 到 11 位，对应端口后缀 `axis_1_pos`。公开 JSON `xumi-records-v1` 按记录及接口导出字段路径、端口后缀、类型、上下界、方向和各层定义位置。其他工具可直接读 JSON，其他连接计划共用同一份声明。
- `codec` 为每个字段生成 `value_*`、`read_*` 和 `mask_*`，打包到 `packed_word`，另从独立的 `raw_word` 解包。只有 `bit` 用 `bit_at`，一位无符号数用 `slice`。总宽为一位时字端口沿用唯一叶类型。没有寄存器、复位或默认赋值。

### 接口和独立接线

[串口计划](../experiments/stage47b/RoundRobinTx.json)把同一个 `Stream8` 绑定三次。每对 `links` 写成左、右两个 `实例.视图`。`forward` 对应的记录从左到右，可选的 `reverse` 从右到左。两个方向分别从第 0 位计数，用于说明各自打包时的布局。连接时保持分立引脚。每个视图明确给出侧别、接口、特化定义和全部逻辑字段到物理引脚的映射。

例如 `a.Queue` 和 `grant.GrantA` 产生 `valid_a = a.valid_out`、`data_a = a.data_out` 及反向的 `ready_out = grant.take_a`。[模板](../experiments/stage21/templates/RoundRobinTx.xum.in)中每个接收实例留一个 `{{实例名}}`。工具只填充这些具名输入。时钟、复位、实例参数和协议逻辑均留在原 Xumi 中。

`connect` 和 `check` 都读取编译器实际特化后的 IR 和 RTL 映射，核对模块身份、数据角色、精确类型、方向、位宽、实参表达式及其源位置。必须另外提供[独立接线表](../experiments/stage47b/RoundRobinTx.intent.json)，按[接线合同](stage-12d.md)覆盖每一个生成输入。表应来自规格或独立的显式实现。表和计划一起写错时，静态检查无法恢复设计意图。

`check` 也可直接检查手写顶层。结果 `xumi-connections-v1` 的 `members` 按目标引脚列出来源、逻辑字段和声明位置，`checked` 按完整实例路径列出双方引脚、绑定和实参的源码位置，并保留硬件源码、布局、连接计划及接线表摘要。失败以 `E_RECORD` 标识。当前支持同一顶层下直接子实例间的数据连接，接受 `--lib`、`--library KEY=FILE`、`-P NAME=VALUE` 和 `--image NAME=FILE`。导入源码库时用逻辑键绑定，生成时临时目录不继承模板旁的相对导入文件。

## 验证与限制

[预登记](../experiments/stage47b/README.md)在 `a8fae32`。实现见 `fef833b`、`73db06b` 和 `e12ca18`。[归档](../experiments/stage47b/results.json)记录编译器、源码、向量、故障和四种输出。独立接线表与[阶段 21 的端点预期](../experiments/stage21/cases.py)逐项核对。三项工程各自的手写与生成顶层都通过解释器和 ORC，逐拍核对沿前、沿后及首拍无沿前值。每版每引擎共 8,269 拍。去除位置的 IR 相同，关闭源码注释的四种产物逐字节相同，因此每份产物只需一轮综合前及综合后回放，合计 24 次。

| 工程 | 组 / 接线 | 拍 | 原状态位 / 综合触发器 | 综合组合单元 SV / V / 字级 / 门级 |
| --- | ---: | ---: | ---: | ---: |
| AxiLoop | 1 / 19 | 69 | 231 / 226 | 722 / 722 / 722 / 690 |
| RoundRobinTx | 3 / 9 | 4,104 | 70 / 70 | 159 / 159 / 159 / 161 |
| Mac2 | 1 / 2 | 4,096 | 96 / 96 | 1,356 / 1,356 / 1,356 / 818 |

硬件回放用 Icarus 12.0 和 Yosys 0.52。RTLIL 原始回放先转写 Verilog。[最终资源复测](../experiments/stage47b/hardware.py)按 [F27](language-feedback.md#f27-综合流程的可比性)把观察和 `synth -flatten -noabc` 分进程，组合单元排除触发器和 `$scopeinfo`。最初沿用阶段 21 的单进程测量，保留在 `2a2a507`。两次输入输出摘要一致，统计口径和流程不同，不横比面积。检查原始 RTLIL 时也必须直接读取，曾额外执行 `proc`，在核查原始单元前引入 `$logic_not`、`$reduce_bool`，现已去除。

- 两路串口各交付 68 字节，复位取消 4 和 3 字节，最长停顿 29 拍。交换队列的完整连接，交换桥上的同宽地址与写数据，或用驻留权重代替激活时，改计划与改实际 Xumi 都能静态定位。绕过检查后分别在第 2 拍 `source_b`、第 3 拍 `rsp_error`、第 3 拍 `act1` 出现独立预期的首差。另拒绝复位冒充数据、一位类型混用、方向错误、错误特化和独立检查缺项。
- 对四个布局共做 27 组独立打包和解包检查。四种输出综合后均为纯接线，逐位核对引脚及常量掩码。将嵌套的 `Pixel` 放入 [VideoEdge](../examples/video/VideoEdge.xum) 替换原有拼接和四个解包表达式，解释器对照 508 拍、1,016 次事件，轨迹相同。该工程未另做 ORC 和全顶层综合。
- [逻辑库复测](../experiments/stage47b/library.py)把两级乘加器改用公开的 `common.math`，两个实例均绑定到 `common$math$$Mac1`，检查清单、顶层、公开及私有模块四份摘要。缺逻辑键和越权实例化私有模块均拒绝。恢复后双引擎再验 4,096 拍。该变体单列，未另做四路综合。

工具能核对声明和接线，协议内部的控制错误仍需独立行为参考。固定字段及端点计划有维护成本，短链可以直接写 Xumi 再用 `check` 核验。上述证据不涵盖通用协议证明、实体器件时序或人类编辑效率。

## 从仓库根复测

```sh
python3 -m unittest discover -s experiments/stage47b -t .
python3 -m unittest discover -s experiments/stage12d -t .
python3 -m unittest discover -s experiments/stage21 -t .
compiler=target/p43/default/release/xumi
jit=target/p43/jit/release/xumi
python3 -m experiments.stage47b --compiler "$compiler" --orc "$jit" --hardware --jobs 4
python3 -m experiments.stage47b.library --compiler "$compiler" --orc "$jit"
```

本轮用上面的隔离构建。其他机器可替换为[默认和 ORC 构建](stage-7d3.md)路径。不加 `--hardware` 仍会核对双引擎、声明、四种输出、故障和视频事件，跳过外部综合与硬件仿真。

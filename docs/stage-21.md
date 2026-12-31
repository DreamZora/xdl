# 21　哪些连接适合按组复用

**保留离线候选，继续用独立接线表核对端点。** 四个工程共六组、33 条线，
按字段展开后与手写版生成相同的电路。串口轮询与路由合并器可以复用同一组三线接口。
但两路队列全部换位后，方向、类型和端口仍然合法。乘加链只需两条线，直接写出更容易核查。
本轮没有修改编译器或增加正式语法。

[预登记](../experiments/stage21/PLAN.md)在 `48eb31a`，候选在 `b3a737b`。
`5841165` 锁定显式版故障首差，`7c80cb4` 到 `78931cf` 提交回放及最小反例。
[基线](../experiments/stage21/baseline.json)沿用 `fe1fd44` 的编译器，
[本轮结果](../experiments/stage21/results.json)保存 20b 编译器、工具版本、输入、
首差、实例、四种输出和逻辑库的实际检查。原工程均为公开回归。

## 尝试一组接口

用 Python 3.10+ 从仓库根运行。生成器只输出普通 Xumi。以下命令生成桥与设备间的
19 条接线，并用现有短测完成一次写和一次读清零。

```sh
cargo build --release --locked
mkdir -p target/stage21
python3 -m experiments.stage21.emit AxiLoop > target/stage21/AxiLoop.xum
target/release/xumi target/stage21/AxiLoop.xum \
  --lib examples/axi_lite/AxiBridge.xum --lib examples/axi_lite/AxiDevice.xum \
  --sim examples/axi_lite/short.jsonl
```

可把第一条生成命令的顶层名换成 `RoundRobinTx`、`Fabric` 或 `Mac2`。
[工程声明](../experiments/stage21/emit.py)按逻辑字段名描述每组连接。
例如，下面两端的端口名称完全不同。

```python
from experiments.stage21.emit import stream
from experiments.stage21.groups import End, Link, expand, render

link = Link(stream(12),
            End("pair", dict(valid="active", data="packet", ready="ready")),
            End("core", dict(valid="left_valid", data="left_data", ready="take_left")))
pins = expand([link])
print(render("{{pair}}\n{{core}}", pins))
```

得到 `ready = core.take_left`、`left_valid = pair.active` 和
`left_data = pair.packet`。前一项填入 [pair 的实参](../experiments/stage21/templates/Fabric.xum.in)，
后两项填入 core 的实参。与手写版一样，允许先写反压引用再声明另一个实例。
数据前进和就绪返回在同一周期传递，工具不插入队列或增加延迟。

- [类型与方向](../experiments/stage21/groups.py)由 `Shape` 的正向和反向字典给出。
  两组字段不可重名。端点省略重命名表时要求完全同名。显式重命名必须覆盖全部字段，
  不能把两项映到同一引脚。多个组不能驱动同一个输入。时钟、复位和局部控制仍在模板中。
- `emit` 只做静态展开。[验收程序](../experiments/stage21/__main__.py)另外编译源码，
  读取实际特化签名，核对两端数据角色、类型和映射中的接线来源。源码中漏接及反向赋值
  由编译器报 `E_PORT`。接线意图再由[独立端点表](../experiments/stage21/cases.py)
  交给 [12d 工具](stage-12d.md)检查，不能从刚生成的接线反推期望。
- [12c](stage-12c.md)的 `bit` 和 `uint[1]` 仍然不同。实验中最初按是否有时钟域识别数据脚，
  误拒绝两个无时钟的组合模块。现在直接读 `port_role`，复位脚即使也是一位仍拒绝。
  本轮没有启用试验局部类型或引入隐式扩展、截断。
- 按 [12e](stage-12e.md) 的静态规则，`stream(W)` 接受正整数，串口用 8 位，路由用 12 位。
  路由把三路入口和出口分别按 1+2 分组，目标号从包的第 10 位开始提取两位。
  运行时决定走本地还是转发的条件和选择器保留原样。乘加链的权重装载与旧值采样也保留原样。

## 对照与否决

每个工程分别把显式版、候选版交给解释器，逐拍对照各自原有独立参考，合计每版
8,565 拍。比较相同顶层下去掉 `at` 源区间的 IR，再关闭来源注释，逐字节比较 SV、
Verilog-2001、字级 RTLIL 和直接门级 RTLIL。对应产物相同，每份只做一轮综合前后回放，
共 32 次。基线报告只复核解释器、结构、故障和四种产物摘要。两编译器的共同项一致。

| 工程 | 组数 / 接线数 | 拍数 | 展开状态位 | 综合后通用单元 SV / V / 字级 / 门级 |
| --- | ---: | ---: | ---: | --- |
| [AxiLoop](../examples/axi_lite/AxiLoop.xum) | 1 / 19 | 69 | 231 | 950 / 950 / 950 / 918 |
| [RoundRobinTx](../examples/round_robin/RoundRobinTx.xum) | 3 / 9 | 4,104 | 70 | 234 / 234 / 234 / 236 |
| [Fabric](../examples/noc/Fabric.xum) | 1 / 3 | 296 | 80 | 232 / 232 / 232 / 232 |
| [Mac2](../examples/mac/Mac2.xum) | 1 / 2 | 4,096 | 96 | 1,490 / 1,486 / 1,490 / 918 |

串口从实际串行引脚重建两路各 68 字节，复位取消 4 和 3 字节，最长停顿 29 拍。
路由端口记账为接受 229、交付 223、复位取消 6。AXI 综合后触发器为 226 个，
其余三组分别为 70、80、96。表中统计同一设计经不同后端综合的通用单元，
不能由此推算器件面积、时序或功耗。

**否决只按方向和类型自动决定连接。** 下列四项都能通过接口形状检查，
独立端点表在仿真前均能定位。候选故障在原测试中重现显式版沿后首差。

| 注错 | 首差位置 | 预期 → 实际 |
| --- | --- | --- |
| AXI 互换 32 位地址和写数据 | 第 3 拍 `rsp_error` | 0 → 1 |
| 两路串口队列的 valid、数据和反压整组对调 | 第 2 拍 `source_b` | 0 → 1 |
| 路由前一级的 ready 接到右侧接受口 | 第 2 拍 `taken` | 2 → 0 |
| 乘加后一级把驻留权重当作激活 | 第 3 拍 `act1` | 3 → 255 |

另把路由分组顺序反过来，端点表在 `pair.left_valid` 查出取了第 2 位，预期为第 0 位。
此例只计结构拒绝。仲裁器内部去掉反压条件时，两层接线检查都漏检，原行为参考到第 6 拍
才发现 `offer` 应为 1、实际为 0。这一项仍须独立协议与行为检查。

**不按模板长度决定收录。** 四个手写顶层共 5,541 字节，模板共 4,637 字节，
展开后为 5,791 字节。模板外还有 2,600 字节的工程声明、实例映射、布局和生成入口，
以及可共用的展开检查代码。按字节计没有整体缩短。两路队列重复使用及不同用途间的迁移
支持保留候选，短链和动态路由分支继续显式。缺少独立未见任务、真人编辑与迭代成本对照，
不冻结接口或据此改变默认语言。

## 逻辑库与工程复查

[乘加工程](../experiments/stage21/library.py)在临时目录建 `Arithmetic` 库，公开
`Mac1`，私有 `Mul8`。对照 `import Arithmetic from "math.xum"` 与
`import common.math as M` 配 `--library common.math=math.xum`。核对两个实例和各自的
私有乘法器路径，检查实际绑定，再消除这两组已核对的库名前缀，比较 IR 和四种硬件输出。
两种导入均与原版 4,096 拍一致。缺键报 `E_IMPORT`，尝试直接实例化私有成员报
`E_VISIBILITY`，恢复后 IR 和回放一致。[工程清单](logical-project.md)写锁和锁定构建
均执行同一任务，结果相同并与独立命令的 IR 相符。导入版未另做四路硬件回放。

```sh
XUMI=target/release/xumi python3 -m unittest discover -s experiments/stage21 -t .
python3 -m experiments.stage21 --compiler target/release/xumi
python3 -m experiments.stage21 --compiler target/release/xumi --hardware --logical \
  > target/stage21/replay.json
```

9 项单测通过，含现有源码、生成结果和两版归档共同项的离线核对。未构建时，三项实际编译测试会跳过。`--logical` 另需 Python 3.11+
和支持逻辑键的编译器，`--hardware` 另需 Icarus 和 Yosys。本轮使用 Python 3.14.4、
Icarus 12.0 和 Yosys 0.52。没有重测 ORC、跨时钟接口组合或器件部署。

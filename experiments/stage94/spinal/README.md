# SpinalHDL 1.15.1：生成与回放

从仓库根运行。首次安装需要 curl 和 Maven Central；[fetch.sh](fetch.sh) 固定 20 个 JAR 的坐标。离线机器只需预置同一套 JDK 和 `target/stage94/spinal/jars/`，跳过第一条命令。保留空的输出目录用于新一轮结果。

```sh
sh experiments/stage94/spinal/fetch.sh
out=target/stage94/spinal/out
sh experiments/stage94/spinal/build.sh "$out"
python3 -m experiments.stage94.check "$out" --synth
```

本机用 Temurin OpenJDK 21.0.12.1+1（GPLv2 + Classpath Exception）启动 [Scala 2.13.12](https://repo.maven.apache.org/maven2/org/scala-lang/scala-compiler/2.13.12/scala-compiler-2.13.12.pom)（Apache-2.0）编译器和 IDSL 插件。[SpinalHDL](https://repo.maven.apache.org/maven2/com/github/spinalhdl/spinalhdl-core_2.13/1.15.1/spinalhdl-core_2.13-1.15.1.pom) 的 core、lib、sim、idsl-plugin、idsl-payload 均为 1.15.1，发布 POM 标注 LGPL3，生成器报告修订 `29acb00d94a438b959655fc7db981ac734c2d27c`。编译和生成各用一个新 JVM，均设 `-XX:ActiveProcessorCount=2`，每次使用空的类目录。共同回放用 Python 3.14.4、Icarus 12.0 和 Yosys 0.52。此处只测生成的 SystemVerilog 和通用综合网表。原生 SpinalSim 入口及 VPI 配置见[同版六题回放](../../../docs/stage-94-spinalsim.md)。

## 参数变化与硬件

[Generate.scala](Generate.scala) 集中指定 12 档参数、公共单钟域和顶层名。六个实现共 159 行 Scala，公共入口 33 行，构建与取依赖脚本分别为 17、28 行（含空行和注释）。固定结构直接使用惯用库原语，下面各档均只生成一份电路；未另加缓存或流水级。共同测试台和处理器核不在这份实现量内。

| 实现 | 修改点与机制 | 各档状态位 |
|---|---|---:|
| [FIFO](ShiftFifo.scala) | 8×2 改 17×3，再打开满槽替换。移位后按旧数量减出队位定位新尾槽，写入优先。 | 18、53、53 |
| [乘加](Mac.scala) | (位宽、右移、级数) 由 (5,2,1) 改 (9,4,2)。`SInt` 全积和扩位加法，截断值和有效位一起用 `RegNextWhen` 暂停。 | 8、24 |
| [仲裁](Arbiter.scala) | 2 路改 5 路。`OHMasking.roundRobin` 选源。起点、锁定源各用二进制索引，另存一位锁定标志。 | 3、7 |
| [事件桥](ToggleBridge.scala) | 同一电路换两个时钟日历。各域先用两级 `BufferCC` 释放，再以本地释放信号启用对端释放和请求或确认的两级同步器。 | 14 |
| [矩阵](Matrix.scala) | 4×4 改 3×5。`subdivideIn` 按 3 位切片，按行展开，7 位和，越界选列保持默认零。 | 0、0 |
| [端点](Endpoints.scala) | (基址、个数) 由 (32,2) 改 (64,3)。`Vec` 保存端点字节，完整地址命中且应答后才写或读清。 | 16、24 |

## 首轮记录

按[公共合同](../README.md)及 `8007db50` 的复位期望，首批 FIFO 和乘加 5 档直接通过 RTL 回放；补齐后 12 档首轮编译、RTL 和网表回放均通过，每条路径共 4,462 步。数字回放核对的是事件交付，不测亚稳态或器件时序。

首次统计发现事件桥层次漏计：`05c2680c` 的检查只在 `Trial` 顶层数到 18 个单元、2 个触发器。库生成的 `keep_hierarchy` 让 6 个两级同步器在 `synth -flatten` 后仍是子实例。用下列命令对照 `Trial` 和 `design hierarchy`：按实例展开计 24 个叶单元，含 10 个带使能和 4 个普通触发器。保留原生属性，按实例统计。

```sh
yosys -p "read_verilog -sv $out/cdc.sv; hierarchy -check -top Trial; synth -top Trial -flatten -noabc; stat"
```

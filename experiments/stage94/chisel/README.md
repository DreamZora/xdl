# Chisel：六题十二档

在 Linux x86-64 上，从仓库根安装一次，再离线导出。需 POSIX shell、curl、JDK（含 `java` 和 `jar`）。共同检查另需 Python、Icarus Verilog 和 Yosys。

```sh
sh experiments/stage94/chisel/setup.sh
out=target/stage94/chisel/sv
sh experiments/stage94/chisel/build.sh "$out"
python3 -m experiments.stage94.check "$out" --synth
```

离线机保留同版 JDK，把 `target/stage94/chisel/` 下的 `lib/` 与 `bin/` 按原相对路径复制，保留 `bin/firtool` 的可执行权限，从第二行开始。脚本直接用 Scala 编译器和 Chisel 插件编译，再由 [Emit.scala](Emit.scala) 在同一 JVM 逐档展开为 CHIRRTL，逐文件调用本地 firtool。每次构建使用新的类目录；JVM 可见处理器数和 firtool 编译线程数各限 2。关闭寄存器随机初始化，保留源码位置；测试台负责驱动复位。

## 工具与许可

- 实测 Eclipse Temurin 21.0.12.1+1（OpenJDK，GPL-2.0 含 Classpath 例外），Scala 2.13.18、[Chisel 7.17.0](https://github.com/chipsalliance/chisel/releases/tag/v7.17.0) 及对应插件（Apache-2.0）。[firtool 1.162.0](https://repo.maven.apache.org/maven2/org/chipsalliance/llvm-firtool/1.162.0/) 与 `chisel3.BuildInfo` 指定版本相同，Maven 包声明 Apache-2.0。
- [maven.txt](maven.txt) 固定从 Maven Central 取得的 26 个 JAR，含传递依赖。JLine 用 BSD-3-Clause，scopt 和 com.lihaoyi 组件用 MIT，其余按 POM 为 Apache-2.0。初次用 Coursier 2.1.24 解析 `org.scala-lang:scala-compiler:2.13.18`、`org.chipsalliance:chisel_2.13:7.17.0`、`org.chipsalliance:chisel-plugin_2.13.18:7.17.0`；[安装脚本](setup.sh) 按清单下载，复建无需 Coursier。
- 共同回放使用 Icarus Verilog 12.0、Yosys 0.52（fee39a32），与 Chisel 原生仿真分开。

## 固定结构与惯用写法

同一份参数化实现同时采用[合同](../README.md)的结构和下列惯用机制。改档只改 [Emit.scala](Emit.scala) 中的构造参数；跨域两套时钟日历由公共测试台施加。表中触发器数按档号升序，取自 Yosys `synth -flatten -noabc`；共用处理器和固件不计入总线端点。

| 设计 | 生成与状态 | 触发器位数 |
| --- | --- | --- |
| [FIFO](ShiftFifo.scala) | `Vec` 移位槽加占用计数，弹出后用剩余项数决定入队位置。没有用环形指针队列替代移位结构 | 18、53、53 |
| [乘加](Mac.scala) | `SInt` 全积加宽求和，右移截位后与有效位拼接，共用 `ShiftRegister` 使能 | 8、24 |
| [仲裁](Arb.scala) | `PriorityEncoderOH` 从指针起循环查请求，受阻保存独热获准源，交付才改起点 | 3、8 |
| [跨域](EventBridge.scala) | `withClockAndReset` 指定两个域，`RegNext` 两级采样。本地释放后才采样对端释放；请求和确认分别同步 | 14 |
| [矩阵](Matrix.scala) | 二维 `Vec` 按低位优先拆包，`Seq.tabulate` 展开两个乘积，`MuxLookup` 越界返回零 | 0、0 |
| [总线](Bus.scala) | 八位全地址译码，`Mux1H` 读命中端点，接受时写入或读清 | 16、24 |

六个电路文件共 155 行，公共顶层与展开入口 33 行，安装和构建脚本各 19 行，均含空行。首稿编译、独立解析、RTL 与综合网表逐步回放均通过，后两者各 4,462 步，无失败重试。用安装脚本在空工作目录重建的十二份 SV 与初次导出逐字节一致。这里验证数字事件与共同后端。另见[原生 ChiselSim 回放](../../../docs/stage-94-chiselsim.md)和[独立修改](../../../docs/stage-103-transfer.md)。数字回放不验证物理跨域安全。

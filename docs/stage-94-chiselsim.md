# 第 103 阶段复核：用 ChiselSim 回放第 94 阶段原题

**六题十二档全部通过。** 直接展开[冻结的 Chisel 设计](../experiments/stage94/chisel/)（`b85f9cdf`），用 ChiselSim 7.17.0 的 Verilator 后端执行 4,462 步，共核对 22,873 个输出值。比[第 94 阶段共同后端](stage-94.md)多验证了 Chisel 的原生仿真入口。此处是二态数字回放，处理器题只测独立总线端点；整机、故障注入与跨域结构检查另见原报告。

## 复测

在仓库根按[安装说明](../experiments/stage94/chisel/README.md)准备 Chisel、Scala 2.13.18、firtool 1.162.0 的离线依赖。另需 Python 3、Verilator、GNU Make、Perl 和 C++17 编译器。实测 Linux x86-64、Temurin 21.0.12.1+1、Python 3.14.4、GNU Make 4.4.1、G++ 15.2.0。使用[已有的 Verilator 5.048](../experiments/n5/README.md) 时：

```sh
export PATH="$PWD/target/n5/tools/usr/bin:$PATH"
export VERILATOR_ROOT="$PWD/target/n5/tools/usr/share/verilator"
sh experiments/stage94/chisel/native/run.sh
```

若系统已安装同版 Verilator，只执行最后一行。[脚本](../experiments/stage94/chisel/native/run.sh)输出本轮工作目录，保留 `vectors.json` 和每档的 `workdir-verilator/{compilation-log.txt,execution-script.txt}`。各档顺序运行，JVM、firtool 与 Verilator 编译并行度均限 3。遇到首差即非零退出，给出档号、从 0 开始的步号、采样相位、端口、期望和实测值。

## 采样与实测

[向量生成器](../experiments/stage94/chisel/native/vectors.py)直接读取[公共独立预期](../experiments/stage94/spec.py)（`8007db50`）。位串用十进制字符串传输，Scala 以 `BigInt` 比较，保留最大 112 位的矩阵结果。[驱动](../experiments/stage94/chisel/native/Replay.scala)调用 ChiselSim 的 `Simulator.simulate`，先查真实端口、方向和位宽，再用 `SimulatedModule` 直接控制时钟。关闭随机初始化，不插入自动复位拍。只有九个单钟档的首次复位沿前不比较，因此 `pre` 共 4,453 次、`post` 共 4,462 次。组合阵列两次读同一个稳定输入；`fields` 按端口读数计。

```text
PASS fifo0 pre=255 post=256 fields=1533
PASS fifo1 pre=255 post=256 fields=1533
PASS fifo2 pre=255 post=256 fields=1533
PASS mac0 pre=255 post=256 fields=1022
PASS mac1 pre=255 post=256 fields=1022
PASS arb0 pre=255 post=256 fields=511
PASS arb1 pre=255 post=256 fields=511
PASS cdc pre=1536 post=1536 fields=6144 simultaneous=132 idle=667
PASS array0 pre=168 post=168 fields=1344
PASS array1 pre=166 post=166 fields=1328
PASS bus0 pre=396 post=397 fields=3172
PASS bus1 pre=402 post=403 fields=3220
```

跨域先将 `rst_n` 置高，再按输入拉低，首个沿前就检查异步清零。每步先驱动数据并取 `pre`，将要求上升的时钟全部置高后才调用一次 `run`，取 `post` 后拉回低电平。逐条核对 `cdc/workdir-verilator/execution-script.txt` 与两个 768 步日历：同时沿分别 65、67 步，两钟均无沿分别 328、339 步。各日历中目的钟第 110～180 步停钟时源钟仍有 36、15 沿；源钟第 218～253 步停钟时目的钟仍有 7、18 沿。

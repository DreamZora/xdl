# 第 103 阶段复测：用 SpinalSim 重放第 94 阶段六题

**12 档全部通过。** 用 SpinalSim 1.15.1 和 Icarus 12.0 后端回放 4,462 步，核对 4,453 组沿前值、4,462 组沿后值，共 22,873 次输出端口比对。实际交给仿真器的 12 份 SystemVerilog 与[第 94 阶段](stage-94.md)同版生成器的输出逐字节一致。

| 档位 | 沿前 | 沿后 |
|---|---:|---:|
| fifo0、fifo1、fifo2 | 各 255 | 各 256 |
| mac0、mac1 | 各 255 | 各 256 |
| arb0、arb1 | 各 255 | 各 256 |
| cdc | 1,536 | 1,536 |
| array0、array1 | 168、166 | 168、166 |
| bus0、bus1 | 396、402 | 397、403 |

九个同步复位档按[独立模型](../experiments/stage94/spec.py)跳过首个复位沿前的未初始化值。组合矩阵在两个采样点均取完整位串。总线用两套独立端点轨迹；[CPU 固件联调](../experiments/stage94/cpu/README.md)是另一项检查。

事件桥每份日历 768 步，源周期、目的周期、目的相位分别为 (2,5,0) 和 (5,2,1)。目的域在第 110～180 步停钟，源域在第 218～253 步停钟。两套日历分别含 65 和 67 次同时沿、328 和 339 步无沿，含复位期。两根时钟在同一次 `sleep` 前写入；无沿也检查异步复位和输出保持。

## 从仓库根复测

按[冻结版本](../experiments/stage94/spinal/README.md)装好 JDK 和 20 个 JAR。另需 Python 3.10+、Icarus 的 `iverilog`、`vvp`、`iverilog-vpi` 及开发文件、G++、Boost.Interprocess 头文件和可用的共享内存。本机为 Linux x86-64、Python 3.14.4、Temurin 21.0.12.1+1、G++ 15.2.0、Boost 1.90。已安装依赖后全程离线。如果使用本地解包的 Icarus，先按文末配置 VPI 路径。

```sh
python3 -m experiments.stage94.spinal.native
```

[入口](../experiments/stage94/spinal/native/__main__.py)从 `8007db50` 的模型生成激励和两次采样的预期，再编译 `7b955907` 的 Scala 设计与[测试台](../experiments/stage94/spinal/native/Replay.scala)。SpinalSim 逐档运行 `doSim`，种子 94，检查端口名称、方向、位宽和数值。日志、向量与工作目录在 `target/stage94/spinal/native/`。首差给出档位、从零开始的步号、采样相位、端口和十进制位型。VPI 把非 0/1 位转为二态值；脚本检测到相应警告即判失败。本次未出现该警告，未验证四态传播。

首次用 `ioSet` 枚举端口时 Scala 报访问受限，改用公开的 `getAllIo`。接着 `compile(dut)` 在 fifo0 仿真第 0 时刻未通过端口检查：生成的顶层多出默认域的 `clk_1` 和 `reset`。改用 `generateSystemVerilog` 的 `SpinalReport` 调用 `SimConfig.withIVerilog.compile(report)`，保留原接口。可用以下命令核对工作目录中的真实输入：

```sh
set -e
work=target/stage94/spinal
sh experiments/stage94/spinal/build.sh "$work/out"
for rtl in "$work"/out/*.sv; do
    file=${rtl##*/}
    cmp "$rtl" "$work/native/simWorkspace/${file%.sv}/rtl/$file"
done
```

### 本机非系统安装的 Icarus

本次使用的 `iverilog-vpi --cflags` 额外输出孤立的 `0-3`，并指向系统目录。仅在此布局下，先在临时目录修正参数，显式传入现有的 Boost 和 VPI 路径：

```bash
. .tools/env.sh
bin="$PWD/target/stage94/spinal/vpi-bin"
mkdir -p "$bin"
sed 's/ 0-3 / /g' "$PWD/.tools/iverilog-12.0/usr/bin/iverilog-vpi" > "$bin/iverilog-vpi"
chmod +x "$bin/iverilog-vpi"
export CPLUS_INCLUDE_PATH="$PWD/.tools/boost-1.90/usr/include:$PWD/.tools/iverilog-12.0/usr/include/iverilog"
export LIBRARY_PATH="$PWD/.tools/iverilog-12.0/usr/lib/x86_64-linux-gnu"
export PATH="$bin:$PATH"
```

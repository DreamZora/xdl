# 第 181 阶段：为 GateMate 生成原生位流并独立核验

目标为 **Cologne Chip GateMate CCGM1A1、FBGA324、单个 10 MHz 上升沿时钟**。原生生产使用单个 `xumi` 和[显式器件数据](../experiments/fabric/gm/README.md)。另有一条完全独立的外部参考链。两条路径均无板卡，烧写、上电和电气行为为 `not_run`。

## 先从 Xumi 工程生成镜像

`DATA_ROOT` 为已解包的器件数据根。下列命令只读取设计、约束、初始化数据和指定器件目录内的 `device.json`、`switches.bin`，不安装或调用 EDA。引脚表用于数字核验，不代表具体板卡接线。

```bash
design=experiments/stage181
device="$DATA_ROOT/ccgm1a1-fbga324"
out=$(mktemp -d)
for name in pulse_count masked_bank; do
    xumi implement "$design/$name.toml" --device-data "$device" \
        --pins "$design/native/$name.pins.json" --seed 1 --out "$out/$name"
done
```

`image.bit` 是镜像。用 `report.json` 核对料号、封装、器件修订、端口分配、时钟和资源；`circuit.json` 与 `layout.json` 分别给出实际网表和放置、选路。路由时延权重不等于时序分析；`timing=not_verified`。

## 从原生镜像恢复行为

[独立复验](../experiments/stage181/native/README.md)在宿主使用 gmunpack 校验真实镜像与命令 CRC。依据 Peppercorn 1.15 [原始器件连线](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py)和实际选择器逐级反查信号源、极性、时钟、LUT、寄存器及 RAM。仅用端口表连接测试台，不借用生产端的电路、布局或布线图生成回放。行为核对后，另按全局位地址复查生产网表、占用、互连、配置与缺失时延。

独立恢复只覆盖[当前设备模式](../experiments/fabric/gm/README.md#设备数据的范围)。RAM 为一个上半块，2,048 × 10 位，写时保持，只接受同址读写互斥的设计；不推断 ECC、FIFO 或其他端口模式。实际全零初始化要有完整的 5,120 字节帧；解码工具省略全零块时检查原始命令和载荷，不能把缺失的 SRAM 数据解释为零。

## 外部交叉核验

[GateMate 参考包](../extensions/gatemate/ccgm1a1/package.toml)从同一工程另行构建镜像，借用参考布线图回放解码配置。它不参与原生生产，也不校验原生镜像。

### 复验计数器或掩码 RAM

从仓库根运行。Linux 主机预装 Xumi、Icarus Verilog 12、Yosys 0.52 及随附 ABC、C++17 编译器和 nlohmann-json。将 `XUMI_GM_ROOT` 指向锁定的[目标工具目录](../.github/targets/build.sh)，`XUMI` 指向可执行文件。命令使用 Bash，工程运行不需要 Python。

```bash
set -euo pipefail
pkg="$PWD/extensions/gatemate/ccgm1a1"
example="$PWD/experiments/stage181"
tmp=$(mktemp -d)
g++ -std=c++17 -O2 "$pkg/restore.cpp" -o "$tmp/gmrestore"
"$XUMI" extensions --extension "$pkg" --write-lock "$tmp/task.lock"

name=pulse_count  # 或 masked_bank
args=(gatemate.ccgm1a1:route --extension "$pkg" --locked "$tmp/task.lock"
      --project "$example/$name.toml" --part CCGM1A1 --package FBGA324
      --require timing --require roundtrip --require mapped_replay
      --require routed_replay --require decoded_replay --param seed=1
      --input "ccf=$example/$name.ccf" --input "bench=$example/${name}_tb.v"
      --input model=/usr/share/yosys/gatemate/cells_sim.v
      --input "cpe=$XUMI_GM_ROOT/cpesim.v"
      --input "db=$XUMI_GM_ROOT/share/nextpnr/himbaechel/gatemate/chipdb-CCGM1A1.bin"
      --tool yosys=/usr/bin/yosys --tool iverilog=/usr/bin/iverilog --tool vvp=/usr/bin/vvp
      --tool "nextpnr=$XUMI_GM_ROOT/bin/nextpnr-himbaechel"
      --tool "gmpack=$XUMI_GM_ROOT/bin/gmpack" --tool "gmunpack=$XUMI_GM_ROOT/bin/gmunpack"
      --tool "gmrestore=$tmp/gmrestore")
"$XUMI" physical plan "${args[@]}"
```

先审阅包、模型、测试台及各工具，确认计划为 `ready`。外部程序拥有调用者的权限。`--trust` 不是沙箱。CCF 路径嵌入路由器的 `ccf=...` 参数，须使用普通路径字符；不要用空格或命令分隔符。

```bash
"$XUMI" physical crosscheck "${args[@]}" --trust --out "$tmp/$name"
"$XUMI" physical crosscheck "${args[@]}" --trust --out "$tmp/$name" --check
```

包可搬移，实例化时只解析显式包根、工程根和工具路径。脚本、C++ 适配器源码、模型、工具二进制及数据库的身份分别由包锁、输入约束和任务记录覆盖。替换工程或目标参数要重新创建结果目录，不能覆盖原件。

## 哪些行为有独立判据

| 工程 | 要验证的行为 | 不允许的替代 |
| --- | --- | --- |
| [计数器](../experiments/stage181/pulse_count.xum) | 24 拍，检查同步复位、暂停、满量回绕、再复位；7 个引脚 | 复位前未知值不作零处理；交换低位或漏复位必须失败 |
| [掩码 RAM](../experiments/stage181/masked_bank.xum) | 4,125 拍，2,048 × 10 位、55 个引脚。初值逐字推算，检查首遍顺读、单比特与互补掩码、零掩码、禁止写、复位保留和倒序整表读回 | 必须是一个非 ECC 的 `CC_BRAM_20K`，写时保持，不能改用 FF 或把同址读旧偷换成保持 |

[验收器](../experiments/stage181/check.py)按位维护独立预期，核对 Xumi 解释器每个有效沿前后的值。另由[计数器测试台](../experiments/stage181/pulse_count_tb.v)和[RAM 测试台](../experiments/stage181/masked_bank_tb.v)分别驱动原始 Verilog、映射模型、布线模型和解码后模型。RAM 计数只含实际打开非空掩码的 13 个写沿、30 个启用位。原始模型的 `addra` 为位地址，宽 10 时将 `A_ADDR[15:7]` 和 `A_ADDR[5:4]` 拼接后乘以 10。按所选模式核验写入引脚与实际存储。另保留[双口同址读旧拒绝](stage-138-macro.md)；这类协议不允许用另一种模式补过。

### 如何看参考链结果

- `physical.json` 的 `execution=external_only` 与 `task.json` 绑定工具、工程、模型、种子和产物。核对 `mapped.log`、`routed.log`、`restored.log` 的实际样本。静态输出成功不等于行为正确。
- `route.txt` 是参考布线器的配置。`gmunpack` 从打包后的镜像读出 `unpacked.txt`；按裸片、坐标及字段双向逐一核对，允许省略全零项。重打包逐字节相同，与解码后的行为回放分开判定。
- [gmrestore](../extensions/gatemate/ccgm1a1/restore.cpp)用 [FBGA324 端口表](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/chip.py#L177-L216)及[裸片坐标](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L132-L160)检查每个顶层位连接的 GPIO 和 IOSEL。布线网表中没有实连的空端口在数字模型边界移除。
- [LUT 与寄存器](../extensions/gatemate/ccgm1a1/cpe.hpp)按 [CPE 配置映射](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/bitstream.cc#L307-L433)区分上下半块。先用参考布线的已连接输入、逻辑参数与原配置确定必要的极性修正，再从镜像恢复真值表和触发器参数。时钟、外部引脚、辅助连线仍使用布线图，不能宣称独立反解互连。
- [RAM 适配](../extensions/gatemate/ccgm1a1/ram.hpp)反向处理[分块存储打包](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/pack_bram.cc#L554-L712)。从 128 行每行 40 个低字节在先的配置中，按每 80 位取活动的 40 位；每两行组成一个 320 位 `INIT_xx`。用[原始 RAM 模型](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/gatemate/cells_sim.v#L424-L812)和[布线单元模型](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/cpesim.v)运行，拒绝 ECC、FIFO、级联和两个半块同时活动。
- `report.json` 提供已布线最差模式下的同域建立估计。按路径各段含时钟偏斜求和，对照报告频率。另对照 `route.sdf` 的寄存器、RAM 地址、数据、掩码和使能端点与时钟到输出弧。存在 `SETUPHOLD` 条目不等于实测保持裕量；外部 I/O 路径、保持和板级行为不计入通过。

复验与工具来源见[公开合同](../experiments/stage181/README.md)。不得将这些外部交叉核验结果写成 Xumi 原生位流实现的通过记录。

## 外部参考链的实测结果

[Actions 53141781561](https://github.com/DreamZora/xumi/actions/runs/53141781561/job/164560994909)，Xumi 修订 `0b0f236382943ecae510237835075ddde50eb871001bd55c313e8cdda4de296d`。Ubuntu 26.04 x86-64，见[工具版本](../experiments/stage181/evidence/53141781561/packages.tsv)、[第三方源码修订](../experiments/stage181/evidence/53141781561/sources)与[六次逐项记录](../experiments/stage181/evidence/53141781561/crosscheck.json)。运行 `bash experiments/stage181/check.sh "$XUMI" "$OUT"`，传入新目录。

| 外部交叉核验 | 种子 1 | 种子 7 | 种子 41 |
| --- | ---: | ---: | ---: |
| 计数器：同域最长路径（ns） | 4.516 | 3.568 | 4.781 |
| 计数器：镜像（字节） | 2,185 | 1,850 | 1,930 |
| RAM：同域最长路径（ns） | 5.020 | 4.827 | 4.980 |
| RAM：镜像（字节） | 35,191 | 35,268 | 37,801 |

六组均达到参考链的 10 MHz 同域建立目标，独立检查器核对了计数器 4 个、RAM 工程 44 个活动输入时序端点。计数器 24 拍、RAM 4,125 拍在各数字模型下分别符合预期；每组 RAM 均核实 13 次非空写、30 个启用位和全表读回。交换输出、漏复位、翻转活动半块初始化、修改模型或数据库、混入旧镜像及错误回读依据均被检出，原件恢复后重建一致。双口读旧仍按原协议拒绝。

这里的镜像由参考工具生成，解码后回放依赖参考布线图。原生实现的资源、时序和独立解码结果必须单列，不套用此表。

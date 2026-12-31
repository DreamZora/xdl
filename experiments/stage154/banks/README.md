# 两张系数表如何落入硬 RAM 与乘法器

## 验收判据

直接使用第 153 阶段的多银行相关阵列和 614 拍独立预期。配置 N=2、D=256、S=1。要求两块 RAM 各存一张表；硬乘法器可以共用广播的样本，但两个系数输入必须来自不同银行。核对 38 个物理引脚、RAM 读写地址和实际写入、每路有效积及选中端口的逐拍输出。交换硬乘法器的两个系数来源时，硬件数目及位宽均不会改变，必须在尚未被后续重置掩盖时检出错误。

使用独立目标配置：明确要求 256×8 读旧、4×8 无符号全积及组合模式，指明真实目标工具与模型。布线后复用第 154 阶段硬乘法器端口适配器，补齐零位之前必须在映射网表证实这些位确实为零。保持、外部 I/O 和未测时序弧不计入内部建立结果。

## 同一组工程参数映射到 UP5K

从仓库根运行。使用[第 153 阶段](../../stage153/banks/README.md)的原始三文件和 `device.jsonl`，不复制电路或另设硬件特例。先执行独立预期，再要求真实硬块。映射需要显式选择 Yosys 0.52 和同目录下的 yosys-abc。

```bash
x=target/release/xumi
src=experiments/stage153/banks
d=experiments/stage154/banks
dut=("$src/correlator.xum" --lib "$src/bank.xum" --lib "$src/mac.xum" -P N=2 -P D=256 -P S=1)
"$x" "${dut[@]}" --sim "$src/device.jsonl"
work=$(mktemp -d)
"$x" mapping "${dut[@]}" --target "$d/up5k.toml" --require ram --require product \
  --yosys "$(command -v yosys)" --abc "$(command -v yosys-abc)" --out "$work/mapped"
```

第一条命令核对 614 拍；第二条交付结构映射，`functional_replay` 尚未运行。[配置](up5k.toml)在 Yosys 的 `coarse` 之前使用乘法映射文件，禁止把运算前后的寄存器吸收到 DSP 内。与普通的 16 位 RAM 合同不同，8 位配置使用物理 512×8 模式的部分容量，每个银行只访问 256 个地址。低地址位落在 `RADDR[8]`，其余七位落在 `RADDR[6:0]`，`RADDR[7]` 为零。

完整复测在 Linux x86-64 上另用 Python 3.10+ 标准库、Bash、bubblewrap、jq、GNU coreutils、ldd、awk、Icarus/vvp 12.0 和[带组合乘法时序弧的 nextpnr](../../stage53db/README.md)。`XUMI_ICE_ROOT` 指向 Yosys 安装前缀；nextpnr 编译时指定的外置数据库应在其 `share/nextpnr/ice40` 下。可传第三参另选第 153 阶段源码目录。宿主仅准备独立预期、检查报告和编排外部工具，隔离环境不挂载 Python 或源码仓库。

```bash
bash "$d/recheck.sh" "$x" target/p53/db/rebuild/build/nextpnr-ice40
```

## 共享样本不能代替银行身份

[映射合同](replay.json)和[监测器](bench.v)使用第 153 阶段 `7cd0b7be` 的输入与预期，目标判据为 `66269ab6`。用第 143 阶段解包程序及第 153 阶段开发版程序分别运行[复测](recheck.sh)，结果一致。

- [两个银行](../../stage153/banks/bank.xum#L12)各映射一块 `SB_RAM40_4K`，各有 8 个可达输出位。两份[全积](../../stage153/banks/mac.xum#L9)各映射一个组合 `SB_MAC16`，各有 12 个可达输出位。另有 59 个触发器、64 个 LUT4、22 个进位单元。两处 DSP 名称都含 `tap$gen$0.saved`，这是广播样本的共享来源，不能当作系数来源。[逐脚比对](check.py)从各自的 A[7:0] 确认所属银行的 `word`，另核实 B[3:0] 的样本。
- 映射模型运行 1,228 个电平事件，除第一次复位前的冷启动外逐项核对 1,227 次。原生 `xumi replay` 验证两组各 11 条直连引脚。两块 RAM 的写地址和写数据共享，写选通独立；监测器逐沿按硬件位序还原，实际 544 笔写均比接受晚一个有效沿。再按同址读旧核对 156 个有效积。
- 只在映射网表中交换两个 DSP 的 A 输入，单元和 RAM 连接检查仍通过。第 515 拍沿后（事件 1,030）`total` 预期 2,985（15×199），实际 3,600（15×240），全程 195 处差异。切回原网表后 `mapping --check` 重新生成并核对交付。
- UP5K SG48，20 MHz、种子 41、自动引脚布局，得到 38 个不同的 I/O 位置、97 个 LC、3 个全局缓冲。两块 RAM 的 34 个同步写端点和 18 个外部读控制、地址端点均逐脚出现在详细报告；后者不代表板外 I/O 裕量。SDF 内两块 DSP 的 12 位有效结果合计对应 224 条 A/B 输入弧。内部最差建立估计 19,552 ps，裕量 +30,448 ps；路径经过银行 1 的 A_5 → O_10。报告不包含保持或板级签核。
- 用原始 Yosys 模型回放布线网表时，先核实物理 B 的高位在映射中为零且打包后未连接，只在仿真副本中补回 B[7:4]，再使用[现有端口适配器](../../../extensions/ice40/telemetry_native/dsp_pins.v)。同一 614 拍沿前、沿后值全部吻合。Icarus 对 `total` 提示转换为双向口，测试台不驱动它。

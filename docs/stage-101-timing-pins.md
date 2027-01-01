# 101　器件模型能覆盖哪些路径

**HX1K 的写入检查要按物理脚查表。** 三次布局的 123 条 RAM 写入路径，逐条把预算设为原始 SDF 所需时间加 1 ps，改按该脚的建立时间计算，123 条都从正值变为负值。最容易漏掉的是掩码脚。实际采用的 20 ns 接收时钟下，写入路径最小建立估计仍为 +17,197.489 ps。这些结果适用于固定布线的局部检查。

## F42　逐脚复算建立边界

用 [BufferedMeter](../experiments/stage64ram/BufferedMeter.xum) 重建 HX1K-TQ144 的三次布局，种子为 41、42、43。按[事前判据](../experiments/stage101/timing/pins/README.md)核对每份实际的 50 个动态输入脚。41 条路径来自接收域寄存器，另 9 条读地址与读使能来自外部，不赋予同域余量。RE、WE 固定为高。每次布局都核对两种数据沿共 104 条 SETUPHOLD 和 16 条读出弧，再查 384 对动态端点的连通性、逐段延迟和报告。三次合计拒绝 426 次弧变异和 42 次路径变异。

[逐脚试验](../experiments/stage101/timing/pins/thresholds.py)把 540 ps 时钟到 Q、布线及组合逻辑各段相加，再加捕获脚的建立要求。原始 SDF 统一使用 100 ps。以下 `S` 表示用这个统一值算出的路径总时间，`B` 是改用 IceStorm HX1K 表中该脚最大值后所需时间向上取整。每条路径独立测三个预算，合计 369 个端点和预算组合。表中裕量均按器件表复算，单位 ps。

| 写入脚 | 路径数 | 表内建立要求 | 预算 S+1 | 预算 B−1 | 预算 B |
| --- | ---: | ---: | ---: | ---: | ---: |
| WADDR | 24 | 224.431 | −123.431 | −0.431 | +0.569 |
| WDATA | 48 | 161.310 | −60.310 | −0.310 | +0.690 |
| WCLKE | 3 | 266.511 | −165.511 | −0.511 | +0.489 |
| MASK | 48 | 273.525 | −172.525 | −0.525 | +0.475 |

[原始表](measurements/stage-101/timing/pins/thresholds.csv)按种子和脚保留发射点与预算。比如种子 42 的 WCLKE，`S=2636`，按表为 2802.511 ps。整数预算从 2636 到 2802 ps，统一值都显示非负，而逐脚检查都报负值。这里没有重布线。另将发送时钟改成 1 ns 重新布线，实际 33 条发送路径均违例，最差 −3414 ps。

重读[手册表与器件库](stage-68models.md)，计入一次 727 ps 偏斜预算后，三组正常布局的发送、接收域最小建立估计分别为 +4831、+14929 ps。按开源表最小列追溯每份 25 条直接写入路径，最小条件差额 +94.7927 ps。426 条互连均无独立最小值，16 条掩码保持要求均为零。没有匹配的最小延迟、寄存器控制、封装与负载、实际偏斜及跨域相位证据，三组均为 `incomplete`。另一次违例布局仍保留这些缺项。数字回放和保持检查分别判断。

## UP5K 与 ECP5 的对照

- **UP5K 一拍 8×8。** 使用 [ice40.product 扩展包](../extensions/ice40/product/package.toml)重跑 [30 份布线](../experiments/stage54dsp/results.json)。50 MHz 下，原版 nextpnr 自动布局 0/10 满足内部建立，近邻和双 8 位配置各 10/10。对同一批自动布局的输入补上组合时序数据后，重新自动布局，[10/10](../experiments/stage54dsp/automatic.json) 达标，最小 +4194 ps。此结果只适用于组合旁路及外部寄存器。
- **带内部寄存器的 UP5K。** [六种配置](../experiments/stage59dsp/results.json)的原表各有 349 行，能核对 224 条边界路径。数字模型能看到的内部寄存器组依赖合计 20 对，没有匹配延迟，六个最小周期均为空。保持各自的额外两拍或三拍，把延迟移至 32 或 48 个外部触发器后，六组最小内部建立裕量 +3521 ps。映射和布线后的 24 路数字回放各 65,567 拍一致。中途复位不冲刷外移级，见[复位与适用条件](stage-59dsp.md)。
- **ECP5 硬 RAM。** 针对 [DP16KD 的六份网表](../experiments/stage42ecp/results.json)，Yosys 0.52 与 0.72 模型共 12 次层次核验均报黑盒。SV 两种写法在第 1 拍复位沿后就得到全 X，试验字级输出在第 2 拍首读得到全 X。每份的 24 种定向掩码中，18 种存在未写位依赖该块输出。仅显式 `-nobram` 的分布式实现通过 13,848 拍和另加 438 拍的数字回放。硬 RAM 仍不能替代有完整模型的 HX1K 验收。

## 复测

从仓库根执行。使用普通 release 程序，实跑的编译器摘要前缀为 `b2cb48346dbc`。依赖 [66 的工具链](stage-66route.md)、[68 原始资料目录](stage-68models.md#从仓库根复测)、[53 的隔离布线器与源库](../experiments/stage53db/README.md#复测)和 [42 的 ECP5 模型及数据库](../experiments/stage42ecp/README.md#重建和离线核验)。下方变量指向本机解包的依赖，可换为相同修订的对应目录。ECP5 还用两份显式启用转发的试验构建，复测基线为 `cedfa971`。各次 `--compare` 均按原验收器核对既有归档。

```bash
set -eu
. .tools/env.sh
work=$(mktemp -d "$PWD/target/pins101.XXXXXXXX")
exe=target/release/xumi
lib="$XUMI_ICE_ROOT/share/fpga-icestorm/chipdb/timings_hx1k.txt"
python3 -m experiments.stage66route --compiler "$exe" --out "$work/route" --compare > "$work/route.log"
for suite in stage66arcs stage66paths; do
    python3 -m "experiments.$suite" --routes "$work/route" --library "$lib" --compare
done
python3 -m experiments.stage68models --routes "$work/route" --sources target/p68/models --compare
python3 -m experiments.stage101.timing.pins.thresholds "$work/route" "$lib" > "$work/thresholds.csv"
cmp "$work/thresholds.csv" docs/measurements/stage-101/timing/pins/thresholds.csv

ice=.worktrees/upstream/icestorm-3e2956fe
patched=".tools/nextpnr-up5k-0.9/bin/nextpnr-ice40"
python3 -m experiments.stage59dsp --compiler "$exe" --icestorm "$ice" \
  --patched "$patched" --out "$work/stages" --jobs 2 --compare
python3 -m experiments.stage54dsp --compiler "$exe" --out "$work/dsp" --compare
python3 -m experiments.stage54dsp.automatic --build "$work/dsp" --icestorm "$ice" \
  --patched "$patched" --out "$work/auto" --compare

export XUMI_ECP_ROOT="$PWD/.tools/ecp5-0.9/usr"
export PATH="$XUMI_ECP_ROOT/bin:$PATH"
for f in ram rtlil; do
    cargo build --locked --release --bin xumi --features experimental-$f-forwarding --target-dir "$work/cargo"
    cp "$work/cargo/release/xumi" "$work/$f"
done
python3 -m experiments.stage42ecp --compiler "$exe" --rtl "$work/ram" --word "$work/rtlil" \
  --models target/stage37/yosys-v0.72/techlibs --out "$work/ecp" --jobs 2 --compare
```

# XC7A35T：三个焊球怎样触发整组 I/O 写入

同一个 `a & !b` 接到 K17、L17、M19。把[原来的 LVCMOS33](stage-194-xc7-bank.md#两个真实输入焊球和两种输出去向)改为整组单端 LVCMOS18，如果只改两个输入缓冲和输出驱动，就会漏掉 **54 个配置位**。其中 47 个属于没有接入信号的 IOB，3 个属于实际使用的 IOB，还有 4 个属于该组的 HCLK。

## 在同一器件图上比较

从仓库根运行，`xumi` 需支持[具名配置资源](stage-191.md)。[内部接线](../experiments/stage194/targets/xc7-stepdown/internal.json)用 `tap_A3`、`tap_A5` 和 `tap_O6` 直接观察同一逻辑块；它们不是封装脚。

```sh
d=experiments/stage194/targets
out=$(mktemp -d)
xumi device compile "$d/xc7-stepdown" --out "$out/pack"
for pins in xc7-stepdown/internal xc7-io/pins; do
    dest="$out/${pins##*/}"
    xumi implement "$d/xc7-io/qualify.xum" --device-data "$out/pack" \
        --pins "$d/$pins.json" --seed 1 --out "$dest"
    xumi device inspect "$out/pack" --image "$dest/image.bit" \
        --bit 9306160 --bit 9306097 --bit 9307971 --bit 9304512
done
```

四处依次为 Bank 14 的两个边界单位置、没有使用的 M18 和 HCLK 的一位。预期从片内版的四个 0 变为四个 1，均为实际传输值。查 `owners` 中的 `group`、`triggers` 和 `resource` 或 `member`；`triggers` 是能触发这组写入的所有候选，不代表四个站点同时用了。

## 为什么不为未用脚多建 46 个站点

[器件数据](../experiments/stage194/targets/xc7-stepdown/device.toml)只声明四条焊球通路。M19 换成 M18 时，两个输出位置互换使用状态，但二者的 STEPDOWN 都要写 1。另 46 个位置和 `HCLK_IOI3_X1Y26` 只声明 `resource`，由同一组补写，不提供无依据的引脚或接线。

[X-Ray 的补写规则](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/fasm2frames.py#L200-L268)区分已有特征的 IOB 和未使用的位置。这里所有可用脚按[同一低压模式](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/fasm.cc#L1585-L1592)设置，取两者的并集，仅在使用实际焊球时触发。该规则不能推广到任意混用标准。两个边缘单位置须先检查别名后的局部字号，尤其是 [X-Ray #2574](https://github.com/f4pga/prjxray/issues/2574) 中负下标落到末字的风险。

[独立检查](../experiments/stage194/targets/xc7_stepdown.py)按[预登记](../experiments/stage194/targets/xc7-stepdown-plan.md)从封装表、网格和位表定位各组成员，再用上游 `bitread -C` 恢复所有帧。查看 `profile-replay/xc7-stepdown/report.json` 的 `membership`、`deliveries` 与 `rejections`。固定的对照程序不参与生产。只有同址同路的三焊球稿才与 LVCMOS33 对照 58 个配置位的变化：两个输入各改一位，输出驱动改两位，其余为上述 54 位。ECC 与命令校验另查。

这是未压缩配置报文的数字观察，不含 START。电气条件、PUDC_B 的可选上拉、时序和整片默认配置均未签核，**不能用于实物下载**。

## 首次故障为什么先报 ECC

[Actions 53269129715](https://github.com/DreamZora/xumi/actions/runs/53269129715) 的 `d5680148` 已读回首个三焊球稿，数据位差为 58。注入 U14 缺位时，独立读取器却先报 `ECC 00400027`（读到 6,658，按受损数据应为 947），还没有检查到目标 `IOB_X0Y0 STEPDOWN`。该轮未通过。

故障在[生成错稿的工具](../experiments/stage194/targets/xc7_combined.py)，不在原生交付。U14 是帧 `0x00400027` 的字 0 位 31，前面 2,891 个实帧和 4 个补帧；在大端命令流中位于字节 `60 + 2,895 × 404 = 1,169,640`。错稿改对了位置，但写回 ECC 时覆盖整个字 50，顺带清除了同帧 HCLK 的位 14、15、16。随后按这个损坏的载荷计算命令 CRC，因此 CRC 正确也不能保证帧校验正确。

改为保留字 50 高 19 位，仅清除和重算低 13 位。[故障检查](../experiments/stage194/targets/xc7_stepdown.py)对每个副本先查命令 CRC、所有帧的 ECC 和区间填充，再要求数据位的精确差集等于指定坐标，撤回后恢复完整报文。单独翻转四个 HCLK 位，另将首帧、U14、HCLK 和末个 RAM 帧放在一次改动中，防止同帧或跨区修改相互覆盖。

## 复测：只接一个焊球也写齐 54 位

2027-01-02 UTC · [Actions 53271304150](https://github.com/DreamZora/xumi/actions/runs/53271304150/job/164972343068) · Xumi 0.1.0-alpha.1 `10315696` · X-Ray `c9f02d85`、器件库 `0a0added` · [逐稿结果](../experiments/stage194/targets/xc7-stepdown/evidence/53271304150/report.json) · [原件](../experiments/stage194/targets/xc7-stepdown/evidence/53271304150/original.tar.xz)

`bitread -C` 读回 **16 份**原生报文，每份 2,189,764 字节。逐份按原顺序核对 5,408 个实帧、546,208 个字和 64 行真值，均相符。Bank 34 的六个观察位均未被写成 1。

| 端点 | 份数 | 每份置一的 STEPDOWN 位 | 其中未接入的 IOB |
| --- | ---: | ---: | ---: |
| 全片内及撤回 | 2 | 0 | 0 |
| K17、L17、M19、M18 各单独接入 | 4 | 54 | 49 |
| 两入一出，含换脚、改异或及撤回 | 10 | 54 | 47 |

十份三焊球稿与同修订、同接法的 LVCMOS33 稿分别相差 **58 个数据位**，没有多改真值或路由。撤回后电路、布局和报文均恢复。

[上轮](../experiments/stage194/targets/xc7-stepdown/evidence/53269129715/report.json)卡在 U14 的错稿现在通过 ECC 和命令校验，首差为预期的 `IOB_X0Y0 STEPDOWN`。独立检查器共拒绝两项越界别名及十二项配置故障，包含四处 HCLK 分别缺位。首帧、U14、四个 HCLK 位和末个 RAM 帧同时改动时，数据差集恰为这七处，撤回后整包一致。另把未接入的组员资源改为 `UNKNOWN`，编制器报 `E_DEVICE_DATA`。

复跑选手动 CI 的 `validation=pir`，在同次 [I/O 与原电压对照完成后](../experiments/stage194/targets/xc7-stepdown-plan.md#判据)运行：

```sh
python3 -B -m experiments.stage194.targets.xc7_stepdown target/release/xumi \
    "$RUNNER_TEMP/hardware/xc7-stepdown" "$RUNNER_TEMP/xray"
```

本次只验固定电平标准下的组写与数字通路。未发 START，未验电气约束、时序及实板启动。

[后续冻结版重放](stage-194-frozen.md)分别用 `d1bfd340` 和 `64575bfa9` 重新生成原电压对照及 16 份组写交付。两版均检出相同的 14 个独立反例，所有配对镜像逐字节一致。

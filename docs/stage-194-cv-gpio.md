# Cyclone V：按 U23 封装切换 GPIO 默认值和时钟入口

[器件包](../experiments/stage194/targets/cv-gpio/device.toml)沿用[未压缩传输](stage-194-cv-options.md)，在同一份 SX120F 描述里增加 118 组 GPIO 初值和 8 个可选的外部时钟入口。Xumi 的程序和制包格式不变。**这是 5CSEBA6U23I7 的配置观察件，不可下载。** 测量边界从 GPIO 的 COMBOUT 到 CMUXCR.005.000 的静态选择节点；后级 CLKOUT 驱动极性、电气特性、时序、其他外围默认值与启动行为尚未核验。

## 改接两个输入时，哪几位要变？

在仓库根执行。两次交付共用一个编制包，第一份只用 V11，第二份加入 Y13。

```sh
p=experiments/stage194/targets/cv-gpio
out=$(mktemp -d)
xumi device compile "$p" --out "$out/device"
for top in fanout dual; do
    xumi implement "$p/$top.xum" --device-data "$out/device" \
        --pins "$p/$top.json" --seed 1 --out "$out/$top"
    xumi device inspect "$out/device" --image "$out/$top/image.bit" \
        --bit 53724449 --bit 53798946 --bit 53846784
done
```

| 物理位 | 用途 | 六路都选 V11 | 第 2 路 V11、第 5 路 Y13 |
| --- | --- | ---: | ---: |
| 53724449 | V11 弱上拉，文件字节 24,380 位 1 | 0 | 0 |
| 53798946 | Y13 弱上拉，文件字节 33,772 位 2 | 1 | 0 |
| 53846784 | 第 5 路 CLKPIN_SEL_0，文件字节 39,808 位 0 | 0 | 1 |

表中为[预登记](../experiments/stage194/targets/cv-gpio-plan.md)的期望。再将两路互换，两个球仍在用，上拉不变。第 2、5 路的预选位分别从 0 改 1、从 1 改 0；PRAM 其余位置应不动。不同于该互换，**Y15 和 AA15 共用第 3 路的预选位 49**，要结合主选码 9 或 11 才能判断来源。

## 怎样独立检查空脚、选源与恢复

按[上轮复查](stage-194-cv-options.md#怎样独立复查)得到同个修订的硬件报告及 Mistral 检出和程序后，在同一个 Actions 工作目录运行：

```sh
m="$RUNNER_TEMP/mistral"
python3 -B -m experiments.stage194.targets.cv_gpio target/release/xumi \
    "$RUNNER_TEMP/hardware/cv-gpio" "$m/.worktrees/upstream/mistral-665cb3c2" \
    "$m/build/mistral-cv/mistral-cv"
```

[核对器](../experiments/stage194/targets/cv_gpio.py)先在隔离环境原生生成 12 份观察件，再用固定版本的 Mistral `comp` 根据独立设置生成参照；其输出不进入原生流程。两条路径共用公开的芯片事实，不代表独立实测了硅片。

- **未用位置。** 从封装表和裸片表交集推导 315 个有球槽和 157 个无球槽，区别专用脚与 HPS 复用标记。前者空闲时开弱上拉，后者驱动码为 `000ff`。加上 118 组 VOD 和 8 个 NVR_LOW，预期共 1,697 位置一。占用某个输入只清它的上拉。逐位比较 22,538 位 GPIO 区，包括表中未定义的 3,232 位；这些位置在该模型下应留零，不能推论其物理用途。
- **已用位置。** 八份扇出覆盖 48 条路径，另有双源、互换、片内时钟对和恢复。检查 112 位角落配置与 16 个 OEIN 反相位。独立解析所有页面和列，按主选码解释预选位；每份外部输入设计用八路的 256 个电平组合检查恢复的选择关系，再与程序实际布线核对。片内时钟对另跑原来的 64 个组合。
- **有正确校验码的坏稿。** 漏接地、漏上拉、选错主路或预选、共用位误翻和 OEIN 错相要在读回时拒绝。上轮尚未描述 GPIO 的观察件必须漏掉全部 1,697 位。另查错型号、错封装和断路不可交付，恢复后比较电路、布局和实际字节。结果见 `cv-gpio/report.json` 中的 `deliveries`、`rejections`、`native_rejections`、`diff` 和 `restored`。

## 实测：48 种接法与未用槽的配置均与对照相符

2027-01-02 UTC · [Actions 53313691404](https://github.com/DreamZora/xumi/actions/runs/53313691404/job/165106361717) · Xumi 0.1.0-alpha.1 `b8f04b7f` · Mistral `665cb3c2` · [逐稿读回](../experiments/stage194/targets/cv-gpio/evidence/53313691404/report.json) · [原生交付、对照与依赖原件](../experiments/stage194/targets/cv-gpio/evidence/53313691404/original.tar.xz)

12 份原生报文各 7,007,204 字节，每份与独立生成的对照逐位核对上述 **22,666 位**。GPIO 空闲时置一 1,697 位，单源扇出时 1,696 位，双源时 1,695 位。原包的片内时钟对虽能正常读回，换用本轮判据会检出缺少全部 1,697 个 GPIO 默认值。

- 交换 V11、Y13 时，Mistral 仅报告 PRAM 0 面第 20 位从 0 变 1、第 56 位从 1 变 0。六路全部从 Y15 改接 AA15 时改变了 18 位，**共用的第 49 位没有改变**。故意翻转此位并修复校验，第 3 路分别错选 V12 和 W12，两次均检出。
- 11 份外部输入交付各复查 256 组电平，片内时钟对通过 64 组。错料号、错封装和禁用 `V11_to_sel3` 均未交付。将 V11 第一个 OEIN 位改成 1 并修复两层校验后，原生 `device inspect` 仍从物理位 19,066,239 读出 1，独立核验报错。撤回后该位读出 0，电路、布局和报文字节恢复一致。

[后续冻结版重放](stage-194-frozen.md)中，`d1bfd340` 和 `64575bfa9` 直接使用相同的 GPIO 描述，12 份配对镜像逐字节相同。两版各自与同版 Mistral 对照，8 个独立反例及 3 个无效工程均被拒绝。

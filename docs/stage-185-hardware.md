# 第 185 阶段：从交付字节看换档改变了什么

**九档在同一组九个可行位置上分别选中了不同的站点。** 另一个双输出电路从 `balanced-1` 换成 `balanced-2`，实际网表由一个共享 LUT 改成两份副本，资源占用从 40/100 增至 60/100，最长路径从 800 ps 降到 650 ps。两组镜像的逐位行为、资源和时序均符合[预登记](../experiments/stage185/hardware/README.md)。

2027-01-01，[Actions 53170119916](https://github.com/DreamZora/xumi/actions/runs/53170119916/job/164650133190) 测试 [`ba8834254050dd29e3088454fdd86e1ad12a9f0df1f642bf7e15914aaf0e9396`](https://github.com/DreamZora/xumi/tree/ba8834254050dd29e3088454fdd86e1ad12a9f0df1f642bf7e15914aaf0e9396)，Ubuntu 26.04 x86-64、Rust 1.99.0、release 构建，策略 `xumi-profile-v1`、种子 1。每项用 bubblewrap 隔离生产，宿主程序在交付后独立解码。下文的 ps 来自小型器件的单角数字模型，不是硅上实测。

## 复制一份逻辑是否值得

从仓库根使用带九档实现的 `xumi`。下面每个输出目录都须是新目录。

```sh
d=experiments/stage185/hardware/fanout
for opt in balanced-1 balanced-2; do
    xumi implement "$d/fanout.xum" --device-data "$d" --pins "$d/pins.json" \
        --opt "$opt" --seed 1 --out "target/fanout-$opt"
    od -An -tx1 "target/fanout-$opt/image.bit"
done
```

[电路](../experiments/stage185/hardware/fanout/fanout.xum)要求 q、r 只在 a=1、b=0 时为真。[器件](../experiments/stage185/hardware/fanout/device.toml)用三个字节依次配置中央、西侧、东侧；每个字节高四位是真值，低四位分别控制 a、b 输入和 q、r 输出。先看 `image.bit`，再对照 `circuit.json` 和 `layout.json`：

- `balanced-1` 交付 **4f 00 00**。中央 LUT 同时接通 q 和 r，启用 4 个开关。资源占用 40/100，最长路径 800 ps，在 1000 ps 周期内余 200 ps。总和代价 1.20，小于两侧方案的 1.25。
- `balanced-2` 交付 **00 4e 4d**。西、东两个 LUT 分别接通 q、r，启用 6 个开关。最差建立裕量增至 350 ps，保持裕量仍为 35 ps。平方和代价从 0.80 降到 0.7825。两路仍是组合输出。

三个面积档都选共享，`balanced-3` 和三个时序档都选复制。对复制版的字节副本翻位后，读回器分别检出 r 断路（`00 4e 4c`）、a=1、b=0 时 q 从 1 变为 0（`00 0e 4d`）和 q 有两个驱动（`02 4e 4d`）。

## 一个 LUT 的九种位置

```sh
d=experiments/stage185/hardware/lanes
xumi implement "$d/lanes.xum" --device-data "$d" --pins "$d/pins.json" \
    --seed 1 --opt area-2 --out target/lanes-area-2
od -An -tx1 target/lanes-area-2/image.bit
```

[九站器件](../experiments/stage185/hardware/lanes/device.toml)的 `area-2` 选中第 8 号站（从 0 起），只在末字节出现 `6e`。站点占 10 份，输出开关再占 7 份；不能从 LUT 个数推出这一差别。a 经焊盘、输入开关、表、输出开关、焊盘到 q 共 20 + 25 + 35 + 780 + 20 = 880 ps，b 到 q 为 878 ps。建立由 a 限制，保持两路均有 35 ps。

在 `report.json` 中按 `optimization.winner` 与 `runner_up` 找到两条候选。首选 `4A+T=1.56`，次选占 20 份、最长路径 790 ps，代价 1.59。只占 15 份的另一候选也得 1.59，但最差一项更高，不能挤掉次选。九档的首选位置、总占用、最长路径和次选占用逐项符合[九站表](../experiments/stage185/hardware/README.md#同一张表九条路)。

## 收紧约束时怎样改选

| 只改一项 | 交付结果 |
| --- | --- |
| 周期从 1000 降至 900 ps | 原最省的 1 号站建立违例 90 ps，九档全部淘汰它。`area-3` 转到 8 号站，余 20 ps。`balanced-1` 和 `balanced-2` 分别从 3、6 号转到 6、0 号。 |
| 周期 340 ps，再减 1 ps | 340 ps 时九档只剩 4 号站，建立裕量恰为零。339 ps 时九档均拒绝交付，排障见证为 4 号站，违例 1 ps。 |
| 恢复 1000 ps，输出 min 改为 −26 ps | 4 号站保持裕量为 25 − 26 = −1 ps。`timing-3` 改选 7 号站，保持余 9 ps。 |
| 原约束下仅删除 4 号站出口的角表项 | 即使旧最大延迟仍在，4 号站也因缺弧退出，`timing-3` 改选 7 号站。去掉全部场景时显式要求优化被拒绝，未选档的旧入口仍能产出估计。恢复模型后回到 4 号站。 |

[工程清单](../experiments/stage185/hardware/lanes/xumi.toml)的根配置、`--config fast`、临时覆盖 `--opt balanced-1`、撤回依次交付 8、4、3、4 号站，来源依次是 `project`、`config`、`cli`、`config`。带锁覆盖和改档后沿用旧锁均报 `E_LOCK`，后者定位到 `implementation / config / fast`。恢复并制锁后仍选 4 号站。越级与重复参数也被拒绝。

## 不重新构建，直接查原件

[原始汇总](../experiments/stage185/hardware/evidence/53170119916/report.json)共 59 项：44 项完成优化，1 项保留旧估计，14 项按预期拒绝。按原始输入和镜像复算，44 项的 **212 条逐路径建立与保持检查**均吻合，`timing_analysis.scenarios.status=met`。这里的参考钟只约束组合 I/O，所有原生交付仍标为 `timing=not_verified`、`board=not_run`。真实器件、多时钟、独立保留题及厂商性能按[路线图](roadmap.md#第一批并行交付)另验。

[归档](../experiments/stage185/hardware/evidence/53170119916/native.tar.gz)从 [profile-replay](https://github.com/DreamZora/xumi/actions/runs/53170119916/artifacts/18414745369) 保留逐项输入、命令参数及全部 45 套原生交付文件。拒绝诊断见汇总中对应的 `diagnostic`。例如直接读出两份实际镜像：

```sh
run=experiments/stage185/hardware/evidence/53170119916
for opt in balanced-1 balanced-2; do
    tar -xOzf "$run/native.tar.gz" "fanout-$opt/delivery/bundle/image.bit" | od -An -tx1
done
```

重跑时使用上述受测修订的[隔离入口](../experiments/stage185/hardware/README.md#复跑)与新的目的目录。

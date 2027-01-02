# Cyclone V：选用同一路时钟入口，哪些数据应该一起变？

[实验器件](../experiments/stage194/targets/cv-periphery/device.toml)把 SX120F 的 43 页外围配置（PRAM）放在[原来 7,605 列 CRAM](stage-194-cv-bank.md#从-880-数据字节到-916-字节的普通列)之前。同一份编制包可改时钟来源、改片内扇区或改数据路径。[两处选择的输出](../experiments/stage194/targets/cv-periphery/periphery.xum)和[跨区网络](../experiments/stage194/targets/cv-logic-link/crossing.xum)在同一稿中生成，生产时不读取任何参考镜像。

**两路都用 V11 时，只改动外围数据的一个位和当页校验。** [Actions 53265449316](https://github.com/DreamZora/xumi/actions/runs/53265449316) 以 Xumi `837ee25a` 验证下表全部情形，交付每份 7,005,568 字节。[七份读回](../experiments/stage194/targets/cv-periphery/evidence/53265449316/report.json)中，交换输入选择与交换片内水平时钟都能让三个端点读出 Y13、V11、V11。前者改变外围的两个数据位，后者只改核心。两种扇出各 64 行组合仿真通过。另核对 15 列的 73 个标记、九类损坏或错接和恢复。[原始报告、配置与参考列](../experiments/stage194/targets/cv-periphery/evidence/53265449316/original.tar.xz)。

## 在仓库根复现同源扇出

```sh
d=experiments/stage194/targets
p="$d/cv-periphery"
out=$(mktemp -d)
xumi device compile "$p" --out "$out/device"
for shared in false true; do
    xumi implement "$p/periphery.xum" --lib "$d/cv-logic-link/crossing.xum" \
        --device-data "$out/device" --pins "$p/pins.json" --seed 1 \
        -P SHARED="$shared" --out "$out/$shared"
    xumi device inspect "$out/device" --image "$out/$shared/image.bit" \
        --bit 53847936 --bit 53846784
done
```

按[独立预期](../experiments/stage194/targets/cv-periphery-plan.md)，两位在原稿应为 0、1，改成同源后为 0、0，四次查询的 `sent` 均为真。对应的选择器依次是 CMUXCR.005.000 的第 2 和第 5 路。见 [U23 封装表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-pkg.txt)和[该角落的时钟输入表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-cmux.txt#L73-L78)。这里把 GPIO **片内组合输出**标为对应球位，便于追踪来源；[接脚文件](../experiments/stage194/targets/cv-periphery/pins.json)不能直接用球名代替片内边界。

| 相对原稿的修改 | 第 2、5 路所选来源 | x13、x16、x17 依次追到的来源 | 预期变化 |
| --- | --- | --- | --- |
| 原稿 | V11、Y13 | V11、Y13、Y13 | — |
| `SHARED=true` | V11、V11 | V11、V11、V11 | PRAM 字节 38,788 的最低位和当页校验 |
| 只交换 `primary` 与 `alternate` 的接脚 | Y13、V11 | Y13、V11、V11 | 38,788、38,932 的最低位和当页校验 |
| 只交换 `left_ref` 与 `right_ref` 的接脚 | V11、Y13 | Y13、V11、V11 | PRAM 不变，CRAM 两处 HCLK 换源及相应列校验 |

后两种改动在三处得到相同来源，但走的区域时钟和改动的配置完全不同。程序应从字节查清是外围选了另一只脚，还是水平分支换了扇区。不能只核对最后的来源集合。另查西侧 GIN 更换后，时钟分配不变。

## 已知与未知的分界

- [CMUXCR 主选择](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/gendoc/cmuxcr-links.rst#L20)取 8；[预选、使能与上电值](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/cmuxc-mux.txt)分别按输出号读回。未使用的主选择为 15。CLKPIN.0 和 CLKPIN.2 可同时送到不同输出，同一个 COMBOUT 也可扇出。核对的是静态选源，不是运行时无毛刺切换。
- [驱动表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/gendoc/cmuxcr-dp2r.rst)将 CLKOUT 到 RCLK 的反相标成 `?`。因此观察输出 `sel2`、`sel5` 在驱动器之前，`left_ref`、`right_ref` 在驱动器之后。按 RCLK 编号连接两边的**来源记录**，不连接两边的**电平**。独立穷举这两个边界不表示驱动后真的有两个独立时钟。实际 GPIO 使能、电气配置、波形、速度角和片内消费端检查仍缺。
- [未压缩普通页](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L119-L153)的列号在字内，行号从最长列尾倒数，不能按各列自己的长度定位。地址与文件偏移从 0 起。此片段不含 ORAM 和尾部，未建模部分留白，**不是整片 RBF，不可下载**。

在手动 Actions 的 `validation=pir` 中，先运行同修订的 `cv_window`、`cv_bank` 和 `cv_transport`，再执行：

```sh
python3 -B -m experiments.stage194.targets.cv_periphery target/release/xumi "$RUNNER_TEMP/hardware/cv-periphery"
```

查看 `profile-replay/cv-periphery/report.json`：`deliveries` 是已独立读回的路由与改动，`simulation` 分开给两种扇出做组合仿真，`boundaries` 是标记副本的页序检查，`rejections` 是坏镜像的实际首差。未通过的检查以 `failure` 记录。

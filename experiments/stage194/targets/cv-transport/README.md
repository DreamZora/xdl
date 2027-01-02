# 逐列生成 SX120F 的两种校验

[器件描述](device.toml)是可直接编制的独立静态文件。用同一份编制包换工程，不拼接旧的列数据或校验结果。下列命令从仓库根运行：

```sh
d=experiments/stage194/targets
out=$(mktemp -d)
xumi device compile "$d/cv-transport" --out "$out/pack"
xumi implement "$d/cv-select/pair.xum" --device-data "$out/pack" \
    --pins "$d/cv-bank/pair.json" --seed 1 --out "$out/clock"
xumi implement "$d/cv-logic/split_match.xum" --device-data "$out/pack" \
    --pins "$d/cv-bank/split_match.json" --seed 1 --out "$out/logic"
xumi implement "$d/cv-logic-link/crossing.xum" --device-data "$out/pack" \
    --pins "$d/cv-bank/crossing.json" --seed 1 --out "$out/link"
xumi device inspect "$out/pack" --image "$out/logic/image.bit" --bit 10626808 --bit 10697208
```

每份 **6,966,180 字节**，从第 0 列到第 7,604 列。查询的逻辑地址与[裸列](../cv-bank/README.md)完全相同，原稿为 1、0，另用 `-P KEY=25` 交付到新目录应为 0、1。真值改动分别位于文件中的第 1,382,703 和 1,391,863 字节，均为最低位，另外两列的校验随之改变。坐标和偏移从零计。

| 每列字节 | 内容 |
| --- | --- |
| 0…27 | 首列前 3 字节 `84 3e 01`，末列前 3 字节 `42 9f 00`，其余补零 |
| 28…907 | 220 个小端 32 位字，来自实际物理写入 |
| 908…911 | 逐位平面计算的 EDCRC，小端；九个停算区写四字节零 |
| 912…913 | 两个零字节 |
| 914…915 | 前 914 字节的 CRC16/MODBUS，小端；停算区也校验 |

仅涵盖 [Mistral 665cb3c2 的未压缩 CRAM 列段](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L143-L200)，已观察的位和证据边界沿用[三种内部设计](../../../../docs/stage-194-cv-bank.md)。不含完整默认设置、ORAM、PRAM 和尾部，**不是 RBF，不能下载**。未进行板卡或器件速度签核。

## 怎样独立复核

在 GitHub Actions 的物理检查环境，`validation=pir` 运行[原始列](../cv-bank-plan.md)再运行[传输检查](../cv-transport-plan.md)。命令入口如下，两个输出目录都须不存在：

```sh
python3 -B -m experiments.stage194.targets.cv_bank target/release/xumi "$out/cv-bank"
python3 -B -m experiments.stage194.targets.cv_transport target/release/xumi "$out/cv-transport"
```

报告在 `$out/cv-transport/report.json`。每次原生交付在独立进程中只读取编制包、原始设计、片内绑定和参数；对照程序才读取另一目录中的实交数据。停算段边界标记是额外的合成检查，不属于上述三项电路。

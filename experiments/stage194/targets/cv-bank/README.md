# 同一个 Cyclone V 器件描述交付三份片内电路

此处只观察 5CSEBA6U23I7 的 FPGA 部分，不包含 HPS。每份 `image.bit` 是 **7,605 列 × 880 字节的 CRAM 数据**，不是 RBF。**不可用于下载。** [来源及反例](../cv-bank-plan.md) · [地址推导](../../../../docs/stage-194-cv-bank.md)

从仓库根运行。三个工程使用同一个编制包，均不需要安装 Mistral。

```sh
d=experiments/stage194/targets
p="$d/cv-bank"
out=$(mktemp -d)
xumi device compile "$p" --out "$out/pack"

xumi implement "$d/cv-select/pair.xum" --pins "$p/pair.json" \
    --device-data "$out/pack" --seed 1 --out "$out/clock"
xumi implement "$d/cv-logic/split_match.xum" --pins "$p/split_match.json" \
    --device-data "$out/pack" --seed 1 --out "$out/logic"
xumi implement "$d/cv-logic-link/crossing.xum" --pins "$p/crossing.json" \
    --device-data "$out/pack" --seed 1 --out "$out/link"
xumi device inspect "$out/pack" --image "$out/logic/image.bit" --bit 10626808 --bit 10697208
```

- `pair` 的两路 GCLK 经各自的 SCLK 到水平观察口，输出均与输入相反。只观测电平，不检查动态切换和脉宽。
- `split_match` 让两半 ALM 共享标签输入。上述查询应依次为 1、0。加入 `-P KEY=25` 换一个新输出目录，两位变为 0、1。
- `crossing` 分别从两个 RCLK 出发，此时 TCLK 与来源同相，另有两条相反方向的跨区组合通路。

同一 SCLK 入口不能重复充作两种物理驱动。这里把原跨区题的两个 RCLK → SCLK 入口表示为反相开关，另外四个表示为固定反相逻辑。不要把原来[专用时钟观察窗](../cv-select/README.md)的绑定照搬给本包。未使用的选择器按观察模式的默认码写入，其余未观察位置留零，不代表上电状态。

独立端使用与[原观察窗](../README.md#单独编制-cyclone-v-时钟子图)相同的隔离环境和锁定资料。手动 `validation=pir` 中运行：

```sh
python3 -B -m experiments.stage194.targets.cv_bank target/release/xumi "$out/audit"
cat "$out/audit/report.json"
```

查看 `changes.clock` 与 `changes.branch`，二者应为相同的四个物理位。`tags` 只检验顺序，不用于正式样本。三种设计的 `restore-*` 需分别与 `base-*` 的逻辑、布局和镜像逐字节相同。

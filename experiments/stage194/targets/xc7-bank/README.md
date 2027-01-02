# 从完整 FDRI 载荷定位一个过滤条件

[器件数据](device.toml)覆盖 XC7A35T-CPG236-1 的 5,408 个帧地址，但只有一对 CLB 和 INT 瓦片具有逻辑和连线模型。**输出不含配置命令，不能烧写。** [地址推算](../../../../docs/stage-194-xc7-bank.md) · [预登记](../xc7-bank-plan.md)

从仓库根使用同一份[源码](../xc7-transfer/key_filter.xum)和[片内约束](../xc7-transfer/pins.json)，把保留值从 8 改成 9：

```sh
d=experiments/stage194/targets
out=$(mktemp -d)
xumi device compile "$d/xc7-bank" --out "$out/pack"
for code in 8 9; do
    xumi implement "$d/xc7-transfer/key_filter.xum" -P CODE="$code" \
        --pins "$d/xc7-transfer/pins.json" --device-data "$out/pack" --seed 1 --out "$out/$code"
    xumi device inspect "$d/xc7-bank" --image "$out/$code/image.bit" \
        --site SLICE_X0Y25.A6LUT --bit 9526655 --bit 9523436
done
```

每份载荷应有 2,189,680 字节。两个查询位依次对应键值 8 和 9：原稿 `false, true`，改稿 `true, false`；二者均显式传输。使用 `--device-data "$d/xc7-bank"` 可直接从声明交付，另选未占用的输出目录。

在 GitHub Actions 构建后，从仓库根运行独立检查。宿主准备同[局部观察窗](../xc7-transfer/README.md)的隔离与联网条件。报告写到新目录下的 `report.json`，同目录保留隔离调用：

```sh
run=$(mktemp -d)
python3 -B -m experiments.stage194.targets.xc7_bank target/release/xumi "$run/bank"
```

## 首次交付：配置容量不应掩盖原来能布通的图

[Actions 53233872459](https://github.com/DreamZora/xumi/actions/runs/53233872459)（`32535b88`）[首次失败](evidence/53233872459/report.json)。编制包的地址已逐条吻合，原稿在放置布线就报搜索预算耗尽。与两瓦片观察窗相比，活动图和电路不变，配置从 64,380 位增至 17,408,352 位。原策略超过 1,048,576 位就只抽四个位置，未沿实际连接退回位置选择。

- 先保留四次抽样和同端点替换的原有顺序、结果、计数。仅当配置容量大，活动图与放置候选仍小而抽样无解时，允许在原有选择上限内回溯。限制实际整片重检字节数和保留解数。按[上游漏约束与预算反例](../../../../docs/studies/pir-regressions.md)保留共享位、默认驱动和占用复查；此路径仍按非穷尽处理，搜索失败不能宣布器件无解。
- 不缩短载荷、不修剪逻辑候选、不换种子、不注入目标位置。继续执行[原预登记](../xc7-bank-check.md)，旧换位和容量压力夹具不改预期。给定输入只变传输跨度时，至少要能找到原来的唯一合法解。故意断开必要通路后拒绝，恢复后交付相同布局。

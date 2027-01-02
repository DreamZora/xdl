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

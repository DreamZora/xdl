# 两张六输入表，中间经过一个 INT 选择器

这是 [Artix-7 公开两瓦片数据](../xc7-transfer-plan.md)的数字观察窗，**不能用于配置器件**。输入取自 IMUX，输出在 LOGIC_OUTS 处观察，不是封装接脚。

从仓库根目录用单个 Xumi 交付，目的目录必须未占用：

```sh
d=experiments/stage194/targets/xc7-transfer
xumi implement "$d/key_filter.xum" --device-data "$d" --pins "$d/pins.json" --seed 1 --out first
xumi device compile "$d" --out transfer-pack
xumi implement "$d/key_filter.xum" -P CODE=9 --device-data transfer-pack --pins "$d/pins.json" --seed 1 --out edited
```

输入 `x=1, y=0, key=8` 时应由 0 变为 1。每份 `image.bit` 为 8,888 字节；实交地址范围和独立判据见[预登记](../xc7-transfer-plan.md)。不含 FAR 命令、完整配置包或时序模型。

GitHub Actions 手动选择 `validation=pir`。在[原 XC7 核验入口](../README.md#单独编制-xc7-两瓦片子图)最后一条命令增加 `--xumi target/release/xumi`，另需 Linux、可运行 bubblewrap 的用户命名空间、ldd 和 Python 3.11+。宿主仅为核对公开表联网，每次制包、生产和仿真均在隔离目录进行。附件 `profile-replay/xc7-window.json` 的 `frame_projection` 记录实交结果和每项故障；`xc7-transfer/` 保留独立生产的原始输入、命令、交付目录和进程记录。复跑时使用新的报告目录。

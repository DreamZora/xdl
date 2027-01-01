# 从 Xumi 观察两个扇区的选择位

这是 SX120F 的内部数字观察窗，**不是开发板使用的器件包**。六个输入和两个输出的 `pad` 名是 Mistral 路由表中的导体，不是 U23 焊球。用[两路反相](pair.xum)测试跨扇区独立选源。输出目录必须不存在。

```sh
d=experiments/stage194/targets/cv-select
xumi implement "$d/pair.xum" --pins "$d/pins.json" --device-data "$d" --out pair-image
od -An -t x1 pair-image/image.bit
```

预期为 `82 08 c2 00`。按[四个字段](../cv-select-plan.md)读回：第一扇区选 RCLK.000.018.0018，第二扇区选 RCLK.000.018.0021，左右水平输出分别接第一和第二扇区。把引脚文件复制到其他目录，只换 `x` 与 `y` 两行的值，输出应为 `82 18 40 10`。这里没有 RBF 外壳、未观察位或时序值，不能下载到器件。

手动 Actions 选 `validation=pir`，在 [Cyclone V 独立核验](../README.md#单独编制-cyclone-v-时钟子图)的最后一步加 `--xumi target/release/xumi`。复跑环境需要已安装 bubblewrap、ldd 和可进入用户命名空间的 Linux。联网主机只负责下载锁定的 Mistral 表、安排测试和检查交付；每次生产独立隔离。查看 `profile-replay/cv-window.json` 的 `selector_projection`：`deliveries` 为各拓扑及最后的撤回，`paths` 从实际四字节与公开表恢复；`bit_flips` 与 `producer_errors` 分别记录读回端和生产端反例。原 25 路全表检查仍在顶层。

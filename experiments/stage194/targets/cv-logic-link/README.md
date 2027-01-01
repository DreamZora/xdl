# 在两个水平时钟分区之间交付两条反向数据线

[电路](crossing.xum)把两路 `bit` 分别送到对端，并把两份参考电平送到三个瓦片钟观察点。这里验证的是**内部导体上的组合电平**：两个数据源在 GIN 驱动器之后，两个数据观察点在 GOUT，参考电平从 RCLK 到 TCLK。没有封装、寄存器、CDC 电路、物理时序或上板能力。

从仓库根运行，选择未占用的输出目录：

```sh
d=experiments/stage194/targets/cv-logic-link
xumi implement "$d/crossing.xum" --device-data "$d" --pins "$d/pins.json" --out crossing
od -An -t x1 crossing/image.bit
```

按[位序](../cv-logic-link-plan.md)，前四字节应为 `82 08 c2 00`。复制 [pins.json](pins.json)，交换 `left_ref` 和 `right_ref` 的绑定后改用新输出目录，前四字节应为 `82 18 40 10`，余下 15 字节不变。只拿右边一个瓦片改接左边来源不可行，两个瓦片都经过 HCLKB.016.018.0000。

独立回放环境与[原始 LAB 表](../cv-logic/README.md)相同，手动 Actions 选 `validation=pir`。产物 `profile-replay/cv-window.json` 的 `h3_projection` 记录实际选择条件、逐段驱动、逐份路径、故障和原始诊断。独立读取器单独按公开来源重建选择与极性，最后才和生产布局对账。每轮的完整输入、命令与输出在 `profile-replay/cv-logic-link/`。

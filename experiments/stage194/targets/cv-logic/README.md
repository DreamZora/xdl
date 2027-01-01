# 同一个 LAB 中的双路标签匹配

[电路](split_match.xum)的两路表各有五个地址输入，低两位共用 `tag`。当 `tag=1, first=2` 时第一路地址为 9，把 KEY 从 9 改为 25 后，`hit` 从 1 变成 0，`reject` 仍由第二路决定。

从仓库根运行，使用新目录接收每组结果：

```sh
d=experiments/stage194/targets/cv-logic
xumi implement "$d/split_match.xum" --device-data "$d" --pins "$d/pins.json" --out first
xumi device compile "$d" --out alm-pack
xumi implement "$d/split_match.xum" -P KEY=25 --device-data alm-pack --pins "$d/pins.json" --out edited
cmp -l first/image.bit edited/image.bit
```

预期 `cmp` 只在第 11 和 21 字节报差（从 1 计数），返回 1。每个文件是两个 30 字节的**内部观察窗**。取 5CSEBA6U23I7 的 LAB.016.018，仅覆盖 0、5 号 ALM 的原始表值和模式。端口对应查表地址与表值，不包含 GOUT/GIN 的电平变换、寄存器、板级焊球、RBF 传输和时序；不可上板。两组端口名的前缀是 ALM 编号，T、BT 分别观察上半与下半表值。详见[坐标和反例](../cv-logic-plan.md)。

手动 Actions 选 `validation=pir`。按[时钟子图的核验入口](../README.md#单独编制-cyclone-v-时钟子图)在最后一步加 `--xumi target/release/xumi`，会一并验证本窗。独立端另需 Linux、Python 3.11+、ldd、bubblewrap 和可用用户命名空间。检查 `profile-replay/cv-window.json` 中的 `alm_projection`；`cv-logic/` 保存逐次隔离命令、实际输入、拒绝与交付。两种入口先各自从 60 个字节恢复行为，再按布局和器件声明核对。未观察位的零填充不代表实物复位值。

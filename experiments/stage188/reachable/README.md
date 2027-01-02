# 两个请求条件能否接到不相邻的表脚

[第 188 阶段的原判据](../reachable-pins.md) · 合成架构，2027-01-02 UTC，基线 `6343ce94`。在 [双套隔离入口](../../through197/kits/README.md) 复核此例。它是公开反例，不是另一份独立保留题。

`permit_out = request & !inhibit`。自然顺序 I0…I4 中只有 I1、I3 可达。引脚 1 可直达 I1，也能经过两次反相抵达 I3；引脚 2 只能去 I1。因此不能先把 1 接到 I1 就停止。I0 和 I4 都不可达，交换这两只脚也无效。时钟只作为接口预算的参考。对照稿只把可达输入按 1、2 两条线的次序列在最前面；不改真实线序、物理表行、接脚或时钟。

- 位 0…31 存物理表，行地址低位到高位分别取 I4、I0、I3、I2、I1。原接线要求行址位 2 为 1、位 4 为 0（从零起算），表值为 `0000f0f0`；互换输入约束后为 `0f0f0000`。32…35 位依次开通 1→I1、2→I1、1→中间反相信号、中间信号→I3（再反相）；只许后三条导通。36、37 位是慢、快两条互斥输出，38、39 保留零。
- 每个输入和输出垫最迟 10 ps，每张表 20 ps，去 I1 用 30 ps，去 I3 用 20 + 20 ps。所有最早段均为 5 ps，保持余量分别为 25、30 ps。两种出口中，慢线 720 ps、总占用 2/10，快线 120 ps、总占用 6/10。参考周期 1,000 ps 时，[九档](../../../docs/studies/fabric-profiles.md)的面积三档均选慢线，最慢路径 800 ps；均衡和时序选快线，最慢路径 200 ps。改变表输入顺序不应改变输出取舍。
- 逐稿先读镜像，穷举四组主输入和八种空脚组合，再核对真实网、两次反相及逐端点时延。按[误驱动和未消费字段反例](../../../docs/studies/pir-regressions.md)，断开输入、反向、只反相一次、默认开关短接、写位冲突都须拒绝，不能留下交付目录。只互换表地址轴会得到能通过生产检查的错误镜像，必须由独立读回检出。最后用原编制包恢复。

在仓库根用单个 Xumi 直接复跑，输出目录不能已存在：

```sh
d=experiments/stage188/reachable
out=$(mktemp -d)
xumi device compile "$d" --out "$out/pack"
for opt in area-1 balanced-2 timing-3; do
    xumi implement "$d/permit.xum" --device-data "$out/pack" --pins "$d/pins.json" \
        --opt "$opt" --seed 1 --out "$out/$opt"
    od -An -tx1 "$out/$opt/image.bit"
done
```

预期先是 `f0 f0 00 00 1e`，后两份均为 `f0 f0 00 00 2e`。手动 CI 选 `validation=physical-kits`，看 `physical/features/reachable.json` 中两套程序的选路、反例和恢复。

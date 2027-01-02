# 两条进位线如何改变九档选择

2027-01-02 UTC · 基线 `f10cfaec`。这是[加法段](../adder.md)的公开合成例，手算值单位为 ps。按[漏弧风险](../../../docs/studies/pir-regressions.md)与[多角判据](../../stage189/README.md)，不能把未知值作为零延迟，也不能用一条完整支路掩盖重汇合处另一条未知支路。

两组 3 位输入相加，低段有两位，初始进位为零，高段有一位且有物理进位输入。低段输入的第 1 位不影响第 0 位，故不要求 y、v 到 p 的弧；低段每个输入都影响 r、z。高段的 cin 同时影响 p、z。输出按 q[0] 至 q[3] 排列，末位为溢出。引脚均直连，只有进位线要在两条平行开关之间选。

| 角与开关 | 最晚到达 q[0…3] | 每位最早到达 | 资源 | 镜像字节 |
| --- | --- | ---: | --- | --- |
| slow / thin | 50、50、790、800 | 15 | 2/10 | 01 |
| slow / wide | 50、50、190、200 | 15 | 6/10 | 02 |
| fast / thin | 36、36、676、686 | 10 | 2/10 | 01 |
| fast / wide | 36、36、136、146 | 10 | 6/10 | 02 |

例如 slow / thin 末位的建立路径经低段进位，耗时 10 + 40 + 690 + 50 + 10 = 800；最早到达走高段本地操作数，耗时 5 + 5 + 5 = 15。周期 1000，外部收发预算均为零。两个操作数应分别验收四个输出的建立与保持。按[九档权重](../../../docs/studies/fabric-profiles.md)，面积三档应选 01，均衡与时序六档选 02。

- 周期缩至 799，慢线建立裕量 −1，九档均改选 02。缩至 199，两条线都违例。仅删慢线的最小延迟也应改选 02。
- 单独删除低段 y→z、高段 cin→p 或 cin→z 的任一必要时延，保留同输出的其他完整弧，仍不能交付。
- 若某角或普通时延表主动列出 y→p，它就是必须覆盖的额外物理路径。慢角最晚 991 时，q[0] 建立裕量为 −11；另一角缺项或只给单边时不能报通过。反向、错脚要在制包时拒绝。撤回改动恢复原选择。

在 GitHub Actions 运行 `cargo test --locked --test fabric_adder_timing`。也可从仓库根用单个 Xumi 检查实选镜像：

```sh
d=experiments/stage187/adder_timing
out=$(mktemp -d)
for profile in area-1 area-2 area-3 balanced-1 balanced-2 balanced-3 timing-1 timing-2 timing-3; do
    xumi implement "$d/chain.xum" --device-data "$d" --pins "$d/pins.json" \
        --opt "$profile" --seed 1 --out "$out/$profile"
    od -An -tx1 "$out/$profile/image.bit"
done
```

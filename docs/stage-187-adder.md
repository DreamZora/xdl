# 从加法表达式追到段间进位

使用 [2 位加 3 位的器件包](../experiments/stage187/adder/device.toml)，同一台设备可以保留最高进位、只取回绕结果或对一个操作数加一。以下三个例子不依赖其他工具。

```sh
d=experiments/stage187/adder
out=$(mktemp -d)
xumi device compile "$d" --out "$out/part"
for top in full_sum wrapped increment; do
    pins=$top
    if [ "$top" = full_sum ]; then pins=pins; fi
    xumi implement "$d/$top.xum" --device-data "$out/part" --pins "$d/$pins.json" --out "$out/$top"
    od -An -tx1 "$out/$top/image.bit"
done
```

| 表达式 | 首段 → 末段 | 独立预期 |
| --- | --- | --- |
| `a +& b` | 两输入、初始进位 0 → 末端进位接 q[5] | `77`，31 + 1 得 32 |
| `a +% b` | 两输入、初始进位 0 → 无末端进位脚 | `27`，31 + 1 得 0 |
| `a +& 1` | 单输入、初始进位 1 → 末端进位接 q[5] | `7b`，31 加一得 32 |

## 什么由包决定

```toml
[modes]
pair = {role="adder",a=["p","r"],b=["v","t"],sum=["g","f"],initial=false,carry_out="k"}
upper = {role="adder",a=["r","p","u"],b=["t","v","w"],sum=["f","g","h"],carry_in="j",carry_out="k"}
```

每段计算无符号 `A + B + Cin`。输入和结果均低位在前且等长。省略 `b` 表示第二操作数固定为零；初始进位 `initial` 和物理进位输入 `carry_in` 必须且只能写一个。可选 `carry_out` 为超出本段宽度的位。无隐式寄存器。每个物理脚只能有一个角色。固定设置放到站点的 `writes`，段间可共用一条真实导体，或经显式开关布线。

在 `circuit.json` 中，`adder:2:ab:0:out` 的 `QCO` 和 `adder:3:ab:in:out` 的 `CI` 应接同一网。再到 `layout.json` 查开关，不能从网号推断布线存在。禁用 `link` 会破坏三种电路；只禁用 `exit` 仍允许回绕。该示例的回绕版优先用无出口模式；其他包也可保留未使用的出口。

## 没有固定初始进位，还能加一吗？

若最低位 b 单独接一张反相表，原信号另接高位加法段的 `carry_in`，仍可直接写 `a +% 1` 或 `1 +& a`。因为 a = 2h + b，所以 a + 1 = 2(h + b) + (1 − b)。这个候选的 `mapping` 含 `adder-ci-`，最低位的和由普通逻辑映射，不会占用虚构的加法段输出。首个段的 A0 来自 a[1]，其 Q0 对应结果位 1。保留最高进位时仍需末段出口。只有一位输入时没有高段，沿用原映射。

在[三位样例](../experiments/stage187/adder_entry/README.md)目录运行：

```sh
xumi implement increment.xum --device-data . --pins pins.json --seed 1 --opt timing-3 --out wide
```

预期 `image.bit` 为 `1d`。一输入表的 I0 和两位段的 CI 都读 a[0]，各有一个开关。慢角从 a[0] 到 q[0] 的最长时间为 90 ps，到 q[3] 为 200 ps。反相器和加法段的资源、两条分支的配置和早晚延迟分别核对；只给 CI 路径补时延不能替代反相支路。用 `pir` 的 [`fabric_adder_entry`](../tests/fabric_adder_entry.rs) 另查 23 位回绕、130 位完整和及错接；双套件由 `physical-kits` 核查。

## 候选、时序与限制

在既有逻辑分解之外，映射器优先试较大的段，允许两操作数整条链互换。单操作数链只匹配明确的加一。按实际段库存构造候选，再由布局布线核对独占资源、共享字段与物理可达性。保留原有段组合和普通门实现后，才用剩余预算尝试拆出最低位。每次加法搜索合计最多 2²⁰ 个试探和存储的段，最多试 16 种组合，另保留原逻辑映射。搜索限制不改变源位宽；当前选中结果不证明所有分段方案中最优。

[时序示例](../experiments/stage187/adder_timing/README.md)逐位列出了两个角的延迟。高位操作数不会决定低位和，但不能漏掉低位到高位的进位影响；额外列出的物理弧也须检查。按[预登记](../experiments/stage187/adder.md)用 `pir` 检查超宽跨段、撤回、九档和拒绝条件，`physical-kits` 从实际字节还原并穷举两组 1,024 对操作数和 32 个加一输入。例中位址与延迟来自公开测试夹具；真器件需另验。

## 2027-01-02 UTC · 受测程序 10315696

[物理专项](https://github.com/DreamZora/xumi/actions/runs/53271304150/job/164972343068)通过 129 位加一、撤回、双角与九档。两角的 32 项检查中，原周期 1,000 ps 时面积三档选 `01`，均衡和时序六档选 `02`。缩短至 799 ps 后，慢线差 1 ps，九档均改选快线。缩至 199 ps，两条线都被拒绝。[两套程序](../experiments/through197/kits/README.md#加法和配置帧复验--53271307621)分别恢复三个预期字节；把初始进位错误置一时首差出现在 0 + 0。另见[EG4 的六段实际增量](stage-194-eg4-carry.md)。

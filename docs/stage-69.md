# 69　时序报告中的常量、未用输入和动态端点

**同一份 [Recovery](../examples/stage67/Recovery.xum) 现在可在三种模式下交付双时钟时序报告。** [F44](language-feedback.md#f44-常量输出与动态端点缺失) 的旧包会拒绝两种含固定输出的配置。新版保留每位的生效条件和原始工具告警，只计量有动态起止点的路径。另用[三文件工程](stage-69multi.md)验证同一个端口可以同时含固定、复位后固定和动态的数据位。

## 69a　复现与升级

[事前条件](../experiments/stage69/README.md) `8ac034ef` 固定旧例、比较项和拒绝边界。[原包 1.2.0](../extensions/ihp/sg13g2/package.toml) 和[原锁](../experiments/stage69/legacy.lock) `6b83cc7f` 继续用于 [67d](stage-67area.md)。同一目录和旧锁仍能复现模式 1 的 `E_PORT: uncertain`、模式 2 的 `E_PORT: abandoned` 以及模式 3 的通过。历史拒绝保留为回归条件。

[新版 1.3.0](../extensions/ihp/sg13g2_v13/package.toml) `78b6943a` 用独立目录交付，包名仍为 `ihp.sg13g2`。一次选择一个版本，显式传入目录并使用[对应锁](../experiments/stage69/current.lock)。两个目录各自包含完整的工具代码，运行新版时不需要寻找旧版文件。此次改变只涉及 `dual` 任务，未在编译器或解释器中添加器件判断。

## 69b　逐位判定和报告

[位级证据](../extensions/ihp/sg13g2_v13/engine/dual/endpoints.py)将主钟之外的每个端口位分到一组。原来的主钟清单、时序预算、映射网表和 SDC 都保留。新版报告格式为 `xumi-dual-v2`。

- `endpoint_inventory.ports` 逐位给出方向、位号、时钟、状态、固定值、生效条件和依据。动态位为 `timed`，必须实际出现在从管脚反向恢复的[动态路径表](../extensions/ihp/sg13g2_v13/engine/dual/inventory.py)中。
- `constant` 位沿顶层 IR 的常量、别名、位选、切片和拼接逐位取证，再核对映射后的物理值。字面常量从初态就成立。若经过被优化掉的寄存器，`removed_registers` 还须给出同域同步复位值和下一状态均为相同常量的证明、真实时钟、有效电平和逻辑复位负载。只在首次有效复位沿后采用该证明，初值仍标为未知。寄存器即使在此之前已经碰巧写入该值，工具也不提前采用保证。
- `unused` 输入位在可观察 IR 使用和物理连线上都必须没有负载。穿过位选择和拼接时按实际位号检查。遇到未分析的运算时保守计入所有操作数。复位脚不能列为未用输入。
- `endpoint_inventory.counts` 给出互斥的端口位数。每角的 `expected` 是动态端点对乘以两种检查，分为 `observed` 实测、`waived` 审阅豁免和 `missing` 缺测。违例是实测的一部分。无法证明、端点缺失或警告不符直接拒绝交付，返回码 2。成功交付的缺测数为零。时钟关系未决和真实违例仍分别使用原返回码 3 和 1。
- [逐角复核](../extensions/ihp/sg13g2_v13/engine/dual/report.py)保留原始日志、固定输出名单 `unconstrained` 和原文 `diagnostic`。仅接受与证明一致的 OpenSTA 2.0.17 未约束端点段。数量相同但名单不同、同一位列两次、缺少应有告警和其他警告都会拒绝。每条动态路径按物理起止脚和检查种类核验。

### 两个工程的结果

[独立复测](../experiments/stage69/results.json) `21e93efe` 对照 [67d 的原始基线](../experiments/stage67area/results.json)。对同一模式重新生成的网表、约束、动态端点对和每个时间值均相同。下表给出 10 ns 和 20 ns 理想主钟的结果，固定和未用列是端口位数，末两列为每个工艺角的检查数。

| 模式 | 已计时位 | 固定位 | 未用位 | 动态端点对 | 相关钟实测 | 异步钟实测 / 豁免 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 保留提交位 | 15 | 2 | 1 | 98 | 196 | 192 / 4 |
| 2 协商排空 | 16 | 1 | 1 | 110 | 220 | 216 / 4 |
| 3 允许放弃 | 18 | 0 | 0 | 116 | 232 | 228 / 4 |

模式 1 的 `abandoned` 始终为零。`uncertain` 经过同步寄存器 `unknown_result`，只有首次接收复位沿后才能保证为零。解释器依次采样无沿、仅发送上升沿、接收上升沿和两钟回低时，前者的已知掩码为 1、1、1、1，后者为 0、0、1、1。模式 2 只有 `abandoned` 固定。两组都未使用 `give_up`。

恢复策略共 18 份角视图，实测 3,852 项，另有 36 项首级豁免。修改复位值、下一状态、常量值、动态驱动、有效输入扇出、原始告警和检查记录以及混用旧报告等 14 例均拒绝。交换两个版本的锁另有两次拒绝。[三文件变体](stage-69multi.md) `aa9f7053` 覆盖两套位序，新增 12 份角视图、1,824 项实测和 24 项豁免。合计 5,676 项实测，60 项豁免。多文件变体另有 26,104 个数字事件。

**范围限制。** 当前固定状态证明仅处理顶层、单层寄存器且复位和下一状态都能沿静态接线证明的情形。不能自动证明任意逻辑化简或子实例内部的固定状态。两个动态位相互交换仍可能保留所有可计时的端点，需要独立的功能、接口和逐位接线对照。两套工程均未验证亚稳态、掉电、布线寄生或实板。

## 从仓库根复测

使用 Python 3.11+、Yosys 0.52、OpenSTA 2.0.17 和[三份固定 SG13G2 Liberty](stage-57.md)。`XUMI_LIBERTY` 指向工艺库目录。只执行可信本地工具。下面的单例显式选择新目录和新锁。

```sh
set -eu
compiler=target/release/xumi
pkg=extensions/ihp/sg13g2_v13
work=$(mktemp -d)
"$compiler" --extension "$pkg" --emit extension-lock -o "$work/xumi.lock"
run_recovery() {
    python3 -m xumi_tools extensions --extension "$pkg" --locked "$work/xumi.lock" \
        --run ihp.sg13g2:dual -- examples/stage67/Recovery.xum -P MODE=1 \
        --compiler "$compiler" --liberty "$XUMI_LIBERTY" \
        --timing experiments/stage67area/budgets.xumt \
        --relation experiments/stage67area/related.toml "$@"
}
run_recovery --out "$work/layout"
run_recovery --verify-report "$work/layout/report.json"
```

[联合入口](../experiments/stage69/recheck.sh) `83a38e9d` 可指定任一候选程序和新的输出目录。每次重新制锁、运行旧任务和新任务、逐项比较，交付里保留实际二进制版本和摘要。跨构建比较只允许编译器身份变化。同一组数据分别用 0.6.0 默认版和带 ORC 的构建重建通过，分别执行 10 项单测。显式多时钟仿真仍使用解释器。

```sh
sh experiments/stage69/recheck.sh "$compiler" "$work/check"
```

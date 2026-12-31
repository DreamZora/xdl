# 61　双主时钟层次工程的静态时序覆盖

**[ihp.sg13g2 1.1.0](../extensions/ihp/sg13g2/package.toml) 新增 `dual` 任务。** 对选定的双时钟工程，按每对实际可达的启动与捕获端点，分别检查最坏建立和保持。原 [57](stage-57.md) 的 `clockpaths` 仍只抽查两级同步链。两项任务均由用户显式传入包并调用。1.1.0 需要重新制锁，原 770 项对照重跑未改变观察结果。

## 从仓库根运行

按 [57](stage-57.md) 准备三个固定角 Liberty、OpenSTA 2.0.17 和 Yosys 0.52。新任务对三个角全部重建。只有显式选择的外部任务会运行这些工具。

```sh
cargo build --release --locked --bin xumi
d=examples/stage61
pkg=extensions/ihp/sg13g2
out=$(mktemp -d)
target/release/xumi --extension "$pkg" --emit extension-lock -o "$out/sg.lock"
set -- python3 -m xumi_tools extensions --extension "$pkg" --locked "$out/sg.lock" \
  --run ihp.sg13g2:dual -- "$d/EventMeter.xum" --lib "$d/Toggle.xum" \
  --timing "$d/budgets.xumt" --relation "$d/related.toml" --liberty "$XUMI_LIBERTY"
"$@" --out "$out/run"
"$@" --verify-report "$out/run/report.json"
```

`report.json` 按工艺角记录每个实际端点、时钟、检查类型、裕量或审阅豁免。通过返回 0，真实违例返回 1，输入错误或缺检查返回 2，时钟关系未决返回 3。未决优先于违例，实测违例仍逐角计数。报告与交付文件均须可重建。

- [工程](../examples/stage61/EventMeter.xum)包含两个三位计数器和 [Toggle](../examples/stage61/Toggle.xum) 双向握手。12 位状态分别由两个真实上升沿时钟控制。数据与接口预算来自 [.xumt](../examples/stage61/budgets.xumt)。L0 拒绝把 `reset` 当成普通数据口设置预算，实测 `E_TIMING_TARGET`。本包要求在显式场景文件的 `[resets.端口]` 中给定参考时钟和以 ns 为单位的字符串 `min_ns`、`max_ns`。同步复位被映射到 D 前的逻辑，纳入 12 对复位启动路径。错钟或漏项均拒绝。
- [related](../examples/stage61/related.toml) 由测试场景明确保证两个主钟共享相位参考，沿时刻由波形给出。没有从周期比推断同源，也没有插入物理分频器。[unknown](../examples/stage61/unknown.toml) 保留全部数值计算，同时标明两条未决关系。[asynchronous](../examples/stage61/reviewed.toml) 要求写明审阅理由和逐条源寄存器到第一级的逻辑路径。第二级、同步复位和本域路径不能切除。只授权一条时另一条仍未决。
- [支持范围](../extensions/ihp/sg13g2/engine/dual/intent.py)限两个直连主时钟、上升沿、无复位或同步复位、可追溯到物理 Q 的逐位状态和明确的两级同步链。时钟网络理想，固定输入转换时间 0.1 ns 和输出负载 0.05 pF。实测 [RAM](../examples/storage/ram.xum) 缺完整存储模型，[异步复位和下降沿](../examples/clocks/level.xum) 缺恢复、移除及相关钟路检查，均按 `E_UNMODELED` 阻断。任务不支持锁存器、生成钟、任意门控时钟，不计算布线寄生或硅片亚稳态。

## 逐项核对

[事前判据](../experiments/stage61/README.md) `50bc1e00` 和[独立电路方程](../experiments/stage61inventory/test_inventory.py) `41acf304` 给出 62 对端点。每角 20 对输入到 D、32 对 Q 到 D、10 对 Q 到输出，各查 min 和 max。每个本域各 60 项，两个方向的跨域入口各 2 项。每对只取该检查最差的路径，未穷举所有内部组合分支。

[网表检查](../extensions/ihp/sg13g2/engine/dual/inventory.py) `f2fb60a5` 在读取 SDC 前从实际数据脚反向追到顶层输入与 Q，查对每个状态位的源码位置、实际时钟、同步复位连接、首级标记及同步清零门极性。高有效、低有效、无复位网表各有 62、62、50 对端点，11 处物理变异均拒绝。无复位变体仅验结构。

[路径复核](../extensions/ihp/sg13g2/engine/dual/report.py) `8ec07f25` 再从 OpenSTA 枚举物理端口、寄存器和实际触发时钟，逐对检查真实起止脚、采样相位、I/O 预算、秒值、裕量、豁免和生效 SDC。[六组结果](../experiments/stage61/results.json) `be00924c` 使用同一份典型角映射网表。下表中每格依次为快、典型、慢角结果。

| 条件 | 每角实测 / 豁免 | 建立违例 | 保持违例 | 结论 |
| --- | ---: | --- | --- | --- |
| 10 ns 和 20 ns，明确相关 | 124 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 满足所列检查 |
| 两个异步入口均已审阅 | 120 / 4 | 0 / 0 / 0 | 0 / 0 / 0 | 除豁免外满足 |
| 未给定时钟关系 | 124 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 两条未决 |
| 只审阅一条 | 122 / 2 | 0 / 0 / 0 | 0 / 0 / 0 | 一条未决 |
| 0.5 ns 和 1 ns | 124 / 0 | 14 / 26 / 47 | 0 / 0 / 0 | 建立违例 |
| 输出最小延迟改为 −1.5 ns | 124 / 0 | 0 / 0 / 0 | 10 / 10 / 10 | 保持违例 |

共 2,214 项观测，18 项明确豁免，117 个负裕量。相关场景最差建立裕量为慢角 +7.808515 ns，最差保持为快角 +0.137666 ns。短周期慢角最差 −1.691485 ns，输出预算反例快角最差 −1.312334 ns。

[真实 SDC 变异](../experiments/stage61faults/README.md) `80c6704a` 中 48 次 OpenSTA 均成功退出、未报负裕量，仍被核验拒绝。交换首级与第二级切点时豁免总数相同，按实际引脚检出。多切一对原本不连通的端点时，全部路径观测不变，回写的例外仍能检出。

## 61d 输入转换时间和输出负载的精度

原四位回写会掩盖斜率或负载改变，`25cfa708` 改为六位后，增加 0.000001 ns 或 pF 就能检出。[首轮边界探测](../experiments/stage61faults/README.md#复测) `ad9b7673` 另有六次只增加 0.0000001 的变异。四位、六位回写都相同，但每次有 12～24 个路径观测的原始秒值改变。

`ed7b4ba4` 保留六位完整回写，并逐角生成 `<角名>.precise.sdc`。从中单独核对每个输入的转换时间和每个输出的引脚负载。按固定版本 OpenSTA 2.0.17 的数值行为，先把 ns 或 pF 换算系数取成单精度，乘以十进制输入，结果以单精度 SI 值存放。再除以同一系数，取单精度结果并显示十二位小数。[校验器](../extensions/ihp/sg13g2/engine/dual/report.py)精确对照这些字段，不增加裕量容差。[实际换算回归](../experiments/stage61/test_precision.py)对 128 组值、两个单位、三个工艺角共核对 768 项。

| 输入 | 原值回写 | 增加 0.0000001 后 |
| --- | ---: | ---: |
| `take` 转换时间，ns | 0.099999994040 | 0.100000098348 |
| `ready` 引脚负载，pF | 0.050000000745 | 0.050000101328 |

六次现在均报 `E_SDC`，计入上文的 48 次拒绝。另六次只增加 0.000000000001，换算后与原来的单精度 SI 值相同，实际日志和两种精度的回写也完全相同。它们单列为同值情形，不能当成检出六次时序变化。十二位是输出格式，不能恢复工具内部已丢失的有效位。交付的 SDC 原文和回写文件还按摘要单独核对，实测交付中的 `design.sdc` 增加 0.0000001 后重建报 `E_STALE`。

[CDC 独立数字验证](stage-61cdc.md)另用 12,484 个事件检查 134 次接受、交付与确认返回，覆盖停钟、反压和同时沿。逻辑与三角网表模型按协议判据核对。不能据此推断物理时序收敛，静态检查也不能证明握手正确。

## 完整复测

```sh
for suite in stage61 stage61inventory stage61cdc stage61faults; do
    python3 -m unittest discover -s "experiments/$suite" -t .
done
work=$(mktemp -d)
python3 -m experiments.stage61 --compiler target/release/xumi --liberty "$XUMI_LIBERTY" \
  --out "$work/sta" --compare
python3 -m experiments.stage61faults --design "$work/sta/related" --reviewed "$work/sta/reviewed" \
  --liberty "$XUMI_LIBERTY" --compare
python3 -m experiments.stage61cdc --compiler target/release/xumi --out "$work/cdc" \
  --mapped "$work/sta/related/mapped.v" --liberty "$XUMI_LIBERTY" --compare
```

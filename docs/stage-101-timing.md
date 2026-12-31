# 101　约束来源、引脚覆盖与时序回读

**SG13G2 工程建议换用 [1.3.1](../extensions/ihp/sg13g2_v131/package.toml)，随包重制锁。** 第 101 阶段复现了 [F38](language-feedback.md#f38-时序报告的数值复核) 的另一个漏检。OpenSTA 的输入延迟从 0.2 改成 0.2000001 ns，已有 4 条路径的原始时间改变，六位小数的回写仍完全相同。新版在时钟周期、两个沿、同步复位、数据和逐位输出预算上检查实际十二位回写。原版发行锁仍对应各自的目录。

## 由 Xumi 到实际时序

复用 [EventMeter](../examples/stage61/EventMeter.xum) 和 [Toggle](../examples/stage61/Toggle.xum)。时钟可用 `in tx_clk: clock @period(10000ps)`、`timing clock tx_clk = 100MHz` 或[外部声明](../examples/stage63/budgets.xumt)中的 `clock tx_clk = 10ns`。保留外置端口预算时，前两种写法可去掉文件内相应的时钟声明。单独使用和三者叠加都得到两个主钟、两个子模块时钟绑定，同一份映射网表和相同的有效约束。叠加后每根主钟各有三个来源。L0 只说明绑定与预算，时钟关系要在扩展任务的场景中指定。

下面从仓库根选择新版。使用 [SG13G2 三角 Liberty](../experiments/sta_probe/ihp/README.md)、Yosys 0.52、ABC 和 OpenSTA 2.0.17。Python 3.11+ 用于可选的包任务。工程检查与解释仿真仍由单个 `xumi` 完成。

```sh
source target/p38/env.sh
x=target/release/xumi
pkg=extensions/ihp/sg13g2_v131
work=$(mktemp -d)
"$x" --extension "$pkg" --emit extension-lock -o "$work/sg.lock"
set -- python3 -m xumi_tools extensions --extension "$pkg" --locked "$work/sg.lock" \
    --run ihp.sg13g2:dual -- examples/stage61/EventMeter.xum --lib examples/stage61/Toggle.xum \
    --compiler "$x" --liberty "$XUMI_LIBERTY" --timing examples/stage63/budgets.xumt \
    --relation examples/stage63/related.toml
"$@" --out "$work/dual"
"$@" --verify-report "$work/dual/report.json"
```

[事前判据](../experiments/stage101/timing/README.md)为 `56a89a64`，按[独立方程](../experiments/stage61inventory/test_inventory.py)列出 62 对端点，再由实际 Q 接线识别 12 位状态。每角 124 项，逐项比对起点、终点、检查方向、时间和结论。表中给出三个工艺角的最差裕量。全部数据见[逐角记录](measurements/stage-101/timing/sta.json)。

| 场景 | 实测 / 豁免，每角 | 最小建立 / 保持裕量，ns | 结果 |
| --- | ---: | ---: | --- |
| 10 和 20 ns，同相位，四种来源组合 | 124 / 0 | +7.808515 / +0.137666 | 逐项相同 |
| 两个首级入口经审阅 | 120 / 4 | +7.808515 / +0.137666 | 保留第二级 |
| 缺相位关系 | 124 / 0 | +7.808515 / +0.137666 | 两处未决，退出 3 |
| 仅发送复位最晚改成 10 ns | 124 / 0 | −0.556344 / +0.137666 | 每角 6 项建立违例，退出 1 |
| 输出最早改成 −1.5 ns | 124 / 0 | +7.808515 / −1.312334 | 每角 10 项保持违例，退出 1 |

[F40](language-feedback.md#f40-同步复位与接口预算) 的两个同步复位各控制 6 位。仅改发送复位上界时，其余路径时间不变。对周期、相位、单位、对象、复位参考钟和接口预算的六个非法输入，调换两份外部文件顺序后，首错、位置和原因一致。漏预算或场景与 L0 重复提供复位预算均报 `E_BUDGET`。

[F44](stage-69.md) 另在三种恢复模式各跑相关钟、审阅异步钟。实测 3,852 项、豁免 36 项，动态端点与原始逐项记录一致。固定输出和未用输入分别列出。模式一的 `uncertain` 在首次接收域复位沿前仍未知，四次采样的已知掩码为 0、0、1、1，`abandoned` 从开始即已知。

## 旧包漏过的改变

[反例](../experiments/stage101/timing/faults.py) `3cf76d69` 修改实际 SDC，重新执行 OpenSTA。三角均正常退出且无负裕量。下表四类修改各角的六位回写相同、十二位回写不同。旧版 `dual` 的路径校验器都接受，新版 12 次都报 `E_SDC`。完整报告的重新构建仍独立检查交付文件是否改变。

| 修改对象 | 原值 → 实际设置，ns | 每角原始秒值变化行数 |
| --- | --- | ---: |
| `offer` 最晚 | 0.2 → 0.2000001 | 4 |
| `tx_rst` 最早 | 0.1 → 0.1000001 | 6 |
| `ready` 最早 | −0.05 → −0.0500001 | 2 |
| `tx_clk` 下降沿 | 5 → 5.0000004 | 0 |

最后一行未改变采样上升沿，因此路径时间没有变化。仍须拒绝不合要求的波形。把 `offer` 改成 0.200000000001 ns 则在工具中存为同一个单精度值，回写和原始时间均相同。十二位回写无法恢复已丢失的有效位。

[修复](../extensions/ihp/sg13g2_v131/engine/timing/readback.py) `a4b4949a` 按固定版本的单精度 SI 存储、换算与输出规则重建每条命令，对比实际命令及其出现次数。保留六位检查和每条路径原始秒值检查。单钟任务也改查完整回写，普通预算与相等最小、最大预算各测 246 项。同步链任务核对原始主钟和派生钟源，三角共测 12 项。把两条跨域切点之一挪至第二级时，实测总数仍为每角 120 项，只有 118 项身份相同，工具报 `E_COVERAGE`。对没有连接的引脚额外加假路径，时间未变，仍因回写多一条命令报 `E_SDC`。

升级时使用[新锁](../experiments/stage101/timing/sg13g2.lock)或按上述命令重新生成。新包拒绝旧锁和旧报告。需重放原结果时同时换回 [1.3.0](../extensions/ihp/sg13g2_v13/package.toml)、[旧锁](../experiments/stage69/current.lock)和原工程输入。两次构建的端点、预算和有效测量相同，报告身份随包变更。

## 异步释放及器件边界

[控制引脚测试](stage-timing-controls.md)另以 Verilog 和字级 RTLIL 映射两个异步清零触发器和一个门控单元，三角各测九个场景。基准最差恢复、移除为 +6.780757、+2.077251 ns。只收紧释放窗口后变为 −1.219243、−0.922749 ns。切掉第一位复位时发现两项漏测，第二位仍有两项违例。省略显式脉宽约束时缺六项，门控检查覆盖命令未改变四项结果。原生脉宽表的作用及复位断言脉宽仍无有效证据。

上述 SG13G2 结果限理想时钟、指定 Liberty 和映射网表。未提取布线寄生。另见 [F42 的 123 条 RAM 写入路径、UP5K 和 ECP5 模型复查](stage-101-timing-pins.md)。数字模型可运行不代表最小延迟或内部时序弧完整。

## 重建全部时序样本

还需 Icarus 12.0。[复测入口](../experiments/stage101/timing/__main__.py)为 `980d4dea`。归档中编译器为普通 release 构建 `b2cb48346dbc`。对其他二进制运行时以本次工具身份为准。

```sh
source target/p38/env.sh
python3 -m unittest discover -s experiments/stage101/timing -t .
work=$(mktemp -d)
python3 -m experiments.stage101.timing --compiler target/release/xumi \
    --liberty "$XUMI_LIBERTY" --out "$work/sta"
```

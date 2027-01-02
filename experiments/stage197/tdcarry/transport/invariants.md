# 十处恒为 1 的主帧位置：怎么证明归属？

2027-01-02 UTC · 基线 `c48bbb142` · [三脚未用脚试验](README.md#未用脚与完整分频器相差的-91-位) · [同机 TD 重载边界](../../tdroutes/README.md#仅复核传输不冒充-drc)。只在获准隔离的 TD 环境进行。沿用主机共享锁、CPU 3、断网、无实物。TD 使用原有用户输入的副本，不上传原始记录、位址或软件。所有重载均为观察试验，不接触设备。仅主帧字段可进入本轮投影。

[布局筛选 `8ed542aa2`](https://github.com/DreamZora/xumi/blob/8ed542aa2/experiments/stage197/tdcarry/modes/outside/census.py)在 `connected-9` 七稿的 49 处差异中，排除普通瓦片候选和复位项，剩余 41 处中有十处在已采的 234 份用户布局中始终为 1。[已知误判](../../../../docs/studies/pir-regressions.md)：同址、同值和传输校验相符都不足以证明字段语义；不能由目标稿反推映射或补写外围。校准进程不提供这十处位址或目标 TD 分频器交付。只在最后核对差异与归属。

1. 对照既有[无时钟单表](../../tdpins/README.md)、[双寄存控制](../../tdclock/README.md)、[手写灯与串口](../../tdclock/systems.md)。按真实 PNL 核对有无 P34、P50，P34 走局部线或全局入口，是否有 P23 与片内寄存器。预期无此两输入脚时只有配置相关两位；P34 局部线不应占用全局专用入口；不可从某个格子附近就推断归属。
2. 在单表、手写灯上分别取默认、只改 `DONE_PERSISTN`、只改 `INIT_PERSISTN`、两项都改、恢复。只允许用户 PNL 中这两处已有的 `ENABLE` 属性单独换成 `DISABLE`。不改 JTAG、PROGRAMN。要证实为独立字段，单改必须各有互不交叠的差异，联合修改恰为并集，撤回恢复。必须查实际 PNL 和传输命令；没有变化的候选不能认作证实。
3. 在手写灯上对 P34 与 P50 分开探测：单独撤去输入 IOL 实例、对应 ADC、接口及本身驱动的完整网，再以同接口保留焊盘但移除该网的方式区分脚和走线。另按 P34 的实际全局时钟入口逐边检查：只改变连线，区分进入、穿过和离开 x19y0 的接线。无连接或断开的用户 PNL 可能不被接受；警告、拒绝及改变其他位置须单列，不用缺输入的控制当作有效的整机实现。用另一工程验证可归属字段。对可行的独立逻辑试验保留完整接线与每条实际变更。
4. 每次查工具状态、实际改动与其他属性、1,259 帧的全部变化、局部和两项文件校验、C1 与其他命令。仅在两个独立工程都证实且与先前声明不交叠时，才按相同逻辑条件落在显式测量字段中。任何相同地址的重复要求必须逐项解释，不得重计。原生片段仍不包含前导或启动指令。

### 单表初稿与校准范围

首轮单表五份 PNL 正文比较均失败：两处 `INIT_LUT` 中的进制标记从 `b` 变 `B`，`MACRO:element` 变为大写，六个 `phyID` 被连续编号。按[此前重载规则](../../tdclock/systems.md#第一次-pnl-正文比较没有通过)，保留失败。第二次只取首次重载的未编辑稿，以同一 ADC 和单表传输重测五份，要求按正文直接相等。删除网的对照允许余下 `phyID` 重新按原顺序连续编号；其他文字与实际连线必须逐字相同。不得把断线或缺脚稿称为通过 DRC 的用户设计。

手写灯和串口初读的两处单改分别变化 1 位，共同变 2 位。撤网留脚与完全移除之间，P34、P50 各差 2 位。去掉 `x14y0.gclkiob_5 → x19y0.gckiob_1` 一项变 1 位，去掉 `x19y0.gckio1 → x19y0.vpmx1b` 变 3 位，另三段未见变化。核对两工程逐位相等、组间不交叠后，用先前未参加归属判定的单表与仅局部线连接 P34 的对照分别预测 2、4 个 1；对原生分频灯七稿预期这十位均存在。全局入口必须按原始接线逐段查证，不能把未变化视作已理解。

## 复跑

在上述授权环境从仓库根运行。A 是私有 `through197` 归档，TD、LICENSE_DIR 为安装和许可目录，P 是此前未使用的输出前缀。固定使用 `tdpins/single-163c60f9`、`tdclock/first-b4778b87`、`tdroutes/clk-full-id-2`、`td/20270101-066b90fb`、`tdcarry/modes-outside-1`、`tdcarry/join-td-1` 与 `tdcarry/connected-9`。

```bash
set -eu
umask 077
P="$A/tdcarry/transport-fixed"
tool=(flock -x "$A/.td-session.lock" taskset -c 3 python3 -B -m)
testkit=(experiments.stage197.tdcarry.transport.invariants --archive "$A")
load=(experiments.stage197.tdcarry.transport.reload --td-root "$TD" --license-dir "$LICENSE_DIR")
"${tool[@]}" "${testkit[@]}" prepare --out "$P-first"
mkdir "$P-original"
for design in simple hand serial; do
    "${tool[@]}" "${load[@]}" "$design" --inputs "$P-first/data" --out "$P-original/$design"
done
"${tool[@]}" "${testkit[@]}" prepare --first "$P-original" --out "$P-second"
mkdir "$P-reload"
"${tool[@]}" "${load[@]}" simple --inputs "$P-second/data" --out "$P-reload/simple"
"${tool[@]}" "${testkit[@]}" train --first "$P-original" --controls "$P-reload" --out "$P-trained"
"${tool[@]}" "${testkit[@]}" audit --training "$P-trained" --out "$P-checked"
```

每一步在新目录中写入；在训练与复核目录下分别查 `report.json`。训练只读独立控制，不挂载候选位置或原灯。私有 `data/fields.json` 以实际站点、边及配置项分组，两个配置位按 DONE、INIT 排列。不得把属主报告当作启动配置或已完成硬件验证。

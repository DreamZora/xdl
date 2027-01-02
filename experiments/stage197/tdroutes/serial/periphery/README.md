# 串口四脚的未用脚策略与外围控制

2027-01-02 UTC · 预登记 `64a57eda8`。对照[原生串口整图](../README.md#加入实际函数与状态相关配置)第七次生成的 yadan_monitor/timing-23 三类证据：与 39 处漏写的 1 求交、已有[配置属性的独立控制](../../../tdcarry/transport/invariants.md)、已有[同脚串口的未用脚对照](../../../tdcarry/transport/README.md#未用脚与完整分频器相差的-91-位)。目标原布局和资料已经用于工程改进，不是盲题。只用获准的 CPU 3 本机、共享锁、无网络无设备隔离，不能向仓库提交绝对地址、原始报告、布局、映射或交付原件。

- 校准端不挂载 timing-23 的传输、接线或任何候选差集。先查另外三份既有自有工程、实际接脚、选项和独立更改；`DONE_PERSISTN` 和 `INIT_PERSISTN` 应各控制主帧一位，合改时清除两位。该结论不延伸到 C2、C3、CA、C4 和硬件启动。P34、P50 以及全局时钟若已证明则只复查交集，不重复写入。
- 同样占用 P34、P50、P54、P52 的串口中，按默认上拉、无拉、保持三组独立控制确定两个策略集合，预期各 62 位、不交叠、默认为 0，下拉的差集为二者并集，撤回回到原传输。再用独立非目标布局的同脚串口核验，必须保持其他引脚、设置和全部线路。用已知不同占用的灯作反例。按[上游配置义务与补写反例](../../../../../docs/studies/pir-regressions.md)区分“不写”和显式零；在原生交付环节要求从相反值恢复预期，不能把原生空白误读成已支持。未用脚集合按四脚固定占用另列，不能挂到单个在用脚。
- 对其余两个待辨认位置，先查 233 份布局中实际使用的接脚和物理结构，再选择独立的单项控制及不同布局复核。检查真实回执、每帧、两项文件校验、命令和恢复；仅接受可控因素变化时的完整差集和实际写入。已有证据只证明共同占用而未分离者保持未知。不把恒定值、目标稿差异或邻近位置当作编码来源。训练、合图及读回分别执行。

## 串口时钟共享试验

初审已有[时钟入口](../clocks/README.md)的 62 份单边和末级实验，另两位置一直为 1；原有分频器 `spine3` 设置覆盖了这两处，撤网全清。另在小双寄存器中，任一端进入第 3 轨即置一，最后一个用户离开才清除，左、右分支都相同。不能将它们附在左或右单独一边上。此前未在串口上同时撤去分叉点的出、入边。

1. 选取串口默认稿和 `default-15` 的既有普通导出，不读取目标。固定 P34 与全局入口。先只删 `vtk25 → hpspx3`，再只删 `hpspx3 → hspx3r`，再同时删除，逐项与原稿比较。若两项孤立变化独立且共删时多清除另两位，才测试其是否与中间点的使用有关。另改一段或多段时若仍无法区分则保留不明。断线仅作校准，不得据此宣称通过路由检查。
2. 从[双终端校准](../../../tdclock/README.md)左、右分列独立求交。只有共享设置与串口共删的额外变化逐位一致，且与常规选择位互斥、实际线路和正反向对照均通过，才附着在共同入口上；不是某条单边的独占新码。另用手写灯双向分支核对只撤部分用户和撤回。
3. 对两个串口布局复查全部未用脚选项和默认设置恢复。配置两位按上一轮独立证据，在新布局分别切换并合改；用错误的漏写零、错误用户数和恢复反例检查。器件选择、其余选项、命令及布局不应发生意外改变。

## 在已获准的同机环境复跑

`ARCHIVE` 是本机私有 `through197` 归档，TD 与 LICENSE_DIR 指定安装和授权目录。使用全新的前缀 `p`，保留 [三脚校准](../../../tdcarry/transport/invariants.md)、[首轮未用脚对照](../../../tdcarry/transport/README.md)、[另一串口控制](../pads/README.md)、`clk-mux-td-2`、串口第七份交付和 `serial-residual-classify-1` 归档。先捕获非目标工程；原始布局和设置来源在 [capture.py](capture.py) 中固定。所有训练输入须明确指定。

```bash
set -eu
umask 077
p="$ARCHIVE/tdcarry/serial-periphery"
use=(flock -x "$ARCHIVE/.td-session.lock" taskset -c 3 python3 -B -m)
module=experiments.stage197.tdroutes.serial.periphery
for name in serial hand other; do
    "${use[@]}" "$module.capture" "$name" --archive "$ARCHIVE" --td-root "$TD" \
        --license-dir "$LICENSE_DIR" --out "$p-$name-1"
done
"${use[@]}" "$module" --archive "$ARCHIVE" --out "$p-train-1" train \
    --serial "$p-serial-1" --hand "$p-hand-1" --other "$p-other-1"
"${use[@]}" "$module" --archive "$ARCHIVE" --out "$p-audit-1" audit --trained "$p-train-1"
```

训练与读回分别生成 `report.json`。训练输出中 `data/extra.json` 给合图，按 `device`、`clock`、`unused` 分开使用；`controls.json` 只查无拉、保持分组。实际合图时另核对初始值为 1 的未用脚被显式清零，不把只在旧交付读到 0 计为已经写出。

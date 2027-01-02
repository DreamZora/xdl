# 去掉分频器的 23 个观察输出

2027-01-02 UTC · 基线 `310d2fcd` · Xumi [Actions d1bfd340](https://github.com/DreamZora/xumi/actions/runs/53278589939) · EG4S20NG88/NA，TD 2026.2_SP1。沿用[七稿联合核对](../joint.md)的 expanded 观察范围和[独立读回](../../tdroutes/divider/README.md)，不改变其结论或原件。要解决的问题是：去掉顶层暴露的计数状态，真实 LED 这一条输出能否保住原先完整的反馈与物理选择？

## 先验收没有观察端口的设计

- 从[原分频灯](../divider.xum)只删除 `out q: uint[23] @sys` 和 `drive q = count`，输入只保留 P34 时钟、P50 低有效按键，唯一输出为 P23。首轮直接复用上一轮编制包，去掉工程里观察脚的约束，不给位置提示。若成功，另将 23 个只供观察的站点及独占资源从器件包清除，保留运算本身所需的导体、全部可选开关、占用、时钟和配置位，再从同一程序编制交付。两条路径分别判定。
- 原有输出站点把寄存器与观察点绑在一起，去掉端口后不能因为搜索遇到冲突就增加虚假输出或改用定位脚。按[上游索引和资源误用风险](../../../../docs/studies/pir-regressions.md)，逐网比较**实际驱动的站点与输出脚**、接收者的站点与输入脚、每条开关的标识和方向，不能以新旧网号、单元数量或相同真值代替。只允许消失 23 个外部观察接收端。保留 26 片内状态和 P23 寄存器、6 个进位段、19 个固定门、1 个比较表，实际应有 56 个单元。计数低位辅助表、反相器、使能、两级释放不得优化丢失。
- KEY、INIT、换轨和恢复完全沿用原七稿。每稿与原生带观察脚的交付逐字节比较，并核对与 TD 的 2,927 处绝对值、1,259 帧完整变化集合，依次变位 0、2、49、51、51、2、0。恢复 73 个已覆盖数据端、47 条网及 185 个选择与原照相同；不能借用未覆盖的 15 个。按独立物理表和连接对 23 位计数与两种灯状态穷举下一拍，不从镜像正确推断布线时序。禁止用目标镜像、布局或报告作为新交付输入。
- 旧约束残留、缺 LED、必经通道断开都应在交付前拒绝，无残缺目录；修改网表一个接收端或让引脚错位时即使镜像不变仍应拒绝。恢复原接线和输入再核对。记录首个偏差，不能把预算耗尽说成无解。另测[简写灯](../../../stage194/eg4/yadan_blink.xum)及逐项回退的原始方程，区分写法、物理资源与连接的限制，不能用另一份 RTL 仿真冒充原生交付。

仅在获准的离线 TD 对照环境核查既有归档，不启动 TD，不操作硬件。通过本例仍然不能把已知拓扑当作整片可用的器件描述。

## 原生验证

在授权本机的离线环境从仓库根运行。A 指向原 TD 对照归档根，P 为该目录下的 `tdcarry`，KIT 为上述 Actions 程序与同包 `revision.txt`。以下命令使用首轮保存的编制包，只给生产进程输入三个引脚、当前源码和一份器件数据，不挂载原图、TD 或参考输出。各输出目录必须未占用。

```bash
probe=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.pins_only)
original="$P/join-1/model/expanded"
"${probe[@]}" --out "$P/pinless-prepared" prepare --original "$original"
"${probe[@]}" --out "$P/pinless-produced" produce --kit "$KIT" --original "$original" \
    --compiled "$P/join-prod-1/expanded/pack" --prepared "$P/pinless-prepared"
```

## 简写拆分

在三个物理脚的编制包上用默认 KEY=3、INIT=0。原始对照仍是同接线 TD 分频灯。只交换一个因素，切换后撤回；若能交付，须与原稿的状态、物理驱动和最终字节比较。某项不能交付时，保留真实拒绝和具体候选冲突，不从预算耗尽推断硬件不支持。

| 单改 | 要检验的映射 |
| --- | --- |
| 用条件反相代替片内灯的异或 | 片内状态可保持异或，带专用使能的焊盘位置仍须可用 |
| 只保留片内灯，输出直接接它 | 已观测的物理实现是否仍能生成同沿更新的两份状态，不得隐式增加一级 |
| 对比整个计数值 | 从 23 位比较还原分组边界并驱动同一套复位和使能 |
| 对整个计数字做条件清零 | 能否证明只需清零十个反馈位；位宽与 23 位最高进位都不能截短 |
| 完整原始 [yadan_blink](../../../stage194/eg4/yadan_blink.xum) | 使用与各单改相同的三个物理脚和原始 24 MHz、2 Hz 默认参数 |

每次选择均独立发起。三脚分组原稿再交付一次，要求恢复同一份输出字节。这里测试的是受限网络上相同数字意图的可实现性，不是开放器件原语的完备性。

```bash
"${probe[@]}" --out "$P/pinless-short" variants --kit "$KIT" \
    --prepared "$P/pinless-prepared" --production "$P/pinless-produced"
```

## 按实际字节与接线复查

沿用同一 A 目录。复跑应有[此前的普通信号校准](../../tdroutes/divider/README.md)、[取数](../selector.md)和[联合对照](../joint.md)原件。只在独立核对进程挂入原交付与 TD 用户传输。

```bash
"${probe[@]}" --out "$P/pinless-checked" compare --archive "$A" \
    --prior "$P/join-prod-1/expanded" --production "$P/pinless-produced" \
    --variants "$P/pinless-short" --extended "$P/routing-verify-1" \
    --selectors "$P/select-cal-3/model/divider" --vendor "$P/join-td-1" \
    --reference "$P/join-plans-2/inputs"
```

`report.json` 的 original 表示仍有 102 个可选位置的包，three 表示只剩 79 个位置的包。两组都只能绑定三个端口。先从镜像读取实际接线与表内容、按原物理报告复算反馈，再用单元图和布局核实每一条网的身份。独立对照保留 73/88 个普通数据接收端的真实路由边界，未验证的接线不计入分母外的增量。

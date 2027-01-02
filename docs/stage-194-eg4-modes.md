# EG4：能从镜像确认进位模式，但不能仅靠表值确认求和输出

[分频灯](stage-194-eg4-carry.md)六个进位段、四片 L 逻辑新增 **75 个选择位**。此前的 2,927 位保持不变，七份原生镜像各 3,002 个位置与 TD 相同。另发现三处 E7 接地各漏一位。只用三个不重合的位置判断接地，会把归档中的 6 个非地输入当成地；补齐后均被检出。

2027-01-02 UTC · EG4S20NG88 / NA · TD 2026.2_SP1，6.2.3.218141 · Xumi 0.1.0-alpha.1 [Actions 53278589939，`d1bfd340`](https://github.com/DreamZora/xumi/actions/runs/53278589939) · [判据、隔离及复跑](../experiments/stage197/tdcarry/modes/README.md)

## 保持接线和表值，只改一个选择

两片 L 的寄存器均取 MI，四张表全零。每片测一份基准、13 份单改和六份联合及恢复。若假定属性各占独立位置，[首次训练](../experiments/stage197/tdcarry/modes/evidence/8a754e63/rejected.json)在首片处理第一个 D/E 输入时即与 MODE 冲突。由[两片的单改](../experiments/stage197/tdcarry/modes/evidence/4334c8be/train.json)分离共有的位置，再做[异址 14 份、手写灯 18 份和断开专线 6 份](../experiments/stage197/tdcarry/modes/evidence/aaf37509/verify.json)。每次比较全部 1,259 个主帧的变化位置。

| 单改 | 实际变化 | 能判定的范围 |
| --- | --- | --- |
| LOGIC 改 RIPPLE，两路保留 D | 4 位 | 其中两位与 D/E 选择重合。两路已为 E 时，只变剩余两位，能判别这两种模式 |
| D 改 E，或 C 改 MI | LOGIC 下各 1 位 | RIPPLE 下两片共四次单改 E 到 D 全都不变，编码仍对应 E。不能把 D/E 当成任意可写的独立进位选择 |
| F 由 LUTF 改 FUNC5、改 SUM | 分别 1、0 位 | 只能区分 FUNC5 与非 FUNC5。手写灯里反向由 SUM 改 LUTF 同样不变 |
| FX 由 LUTG 改 FUNC6 或 FUNC7、改 SUM | 分别 1、2 位 | 按整组两位核对。三种编码不同，不能仅由这一点断定六、七输入逻辑实际贯通 |
| 断一条 FCO→FCI，或五条全断 | 0 位 | 只说明当前传输不含可单独辨认的链路选择；仍须按段位置和接线检查进位 |

每片累计 12 个不重复位置。灯的 RIPPLE 每片明写其中 10 位，未声明 C/MI 的不补；四片 LOGIC 有 8 位模式和 7 个 FUNC5 出口。原来的 24 张进位表仍只代表这套加一签名。F 的 12 个非 FUNC5 码均不单独证明是 SUM。不能把签名或同码选项扩展到任意算术。

## 真实布局和原生七稿

[归档核对器](../experiments/stage197/tdcarry/modes/history/README.md)在校准前独立固定，未读取单改传输。234 份是原有工程的布局、策略与种子组合，其中两份为已见对照，其余 232 份分组复核。[共 3,967 片 L](../experiments/stage197/tdcarry/modes/evidence/4334c8be/history.json)；1,330 片 RIPPLE、2,316 片 LOGIC，321 片未明写 MODE。15,957 个明确选择对应的 22,263 次位值检查无差，也没有同址冲突。其中 2,660 个 F 选择有别名，另有 19,746 个属性槽未声明，均不计作可唯一反解。

[制包](../experiments/stage197/tdcarry/modes/evidence/aaf37509/model.json)只用已校准的相对位置和原有站点，在 13 个站点加 60 + 15 个写入。与原包相比，每稿新增 43 个一，其余 32 位是显式写零。[独立读回](../experiments/stage197/tdcarry/modes/evidence/aaf37509/audit.json)对 7 × 3,002 个位值逐一检查。单元、位置与接线均未改变；依次改比较键、片内时钟、两端初值、再次换键、撤回时钟及初值、全部撤回，含首稿的变化数为 0、2、49、51、51、2、0，最后恢复原始字节。两条路径分别按实际单元图和镜像表值、已知接线复算，每稿各覆盖 16,777,216 组计数及灯态。

缺输出声明、把写入放到错误的片、重算帧校验后破坏模式或输入输出选择均被检出。若让已用焊盘反写同一位，原生生成报 `E_IMPLEMENT`，没有留下交付目录。

## E7：去掉重合位为何会误认接地

三处 E7 输入的九位旧码，各有六位与 z3 模式、输入和输出选择重合。五次不改接线的单改能覆盖这六位的变化，表明不能把它们全归为接地所用。物理地址只计一次，原有选择与接地两边的核对都要保留。

[只查其余三位](../experiments/stage197/tdcarry/modes/evidence/ebf80366/rejected.json)能区分三个重复出现的来源和闲置状态，但漏掉了罕见接法。于是保持两份灯的模式、真值和其余布线，分别解除每处 E7 接地，再全断和恢复。[两列各六次重载](../experiments/stage197/tdcarry/modes/evidence/5d2ffcf8/residual.json)的主帧差分均为 0、2、2、2、6、0 位。单点差分中的两位只有一位在原三位内；另一位是旧九位也没有的真实变化。把这两位与未重合的三位合并得四位。

| 原布局组 | 已用 E7 | 其中接地 | 其中非地 | 闲置块次 | 三位误认 | 四位误认 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 原训练 108 份 | 316 | 285 | 31 | 264,284 | 3 | 0 |
| 原复核 72 份 | 216 | 198 | 18 | 176,184 | 3 | 0 |
| 另查 52 份 | 153 | 141 | 12 | 127,247 | 0 | 0 |

四位联合判定未漏掉 624 次接地，也未把 61 次非地或 567,715 次闲置误作接地。在这些样本中，单独使用两位差分也能区分地与非地；仍保留原三位的核对，不据此宣称能区分所有来源。旧九位在这些布局上同样未误认，却在每处 E7 少写一个实际变化的位，说明从已发出的镜像辨认接法与正确产生配置是不同的检查。

联合使用时，每个 E7 的六个同址位只计一次。三处共扣除 18 个重复地址，再补 3 个不同的新地址。**七稿的 3,002 位只含原 2,927 位与模式选择**；接地合图另计。这些数字不代表全片布线、时序签核或实板结果，不能据此下载。

## 七稿差分看不见的 25 个设置

[第九份合包](stage-194-eg4-whole.md)用 [Actions 的 `b8f04b7f`](https://github.com/DreamZora/xumi/actions/runs/53313691404) 核对 4,205 个位置，仍缺 49 个一。旧网格能命中其中六处。[其余 43 处](../experiments/stage197/tdcarry/modes/outside/evidence/8ed542aa2/baseline.json)中，两处归入片内 SRMUX、十处在 234 份归档中未变、六处与 P23 同现，这三组另行复核。本组完成 195 份受控重载，对最后 **25 处** 提供不借用待验灯位流的新增声明，四组没有重复地址。[预登记与复跑](../experiments/stage197/tdcarry/modes/outside/README.md)

| 控制 | 受控变化 | 相对第九份合包新增 |
| --- | --- | ---: |
| [M 半块钟入口](../experiments/stage197/tdcarry/modes/outside/evidence/01bb89d8b/clock.json) | 同轨保留 L 用户，断开 M 的入口或整支各改三位，仅断后两段不变。两轨合计五位，原先只核实四位 | 6 |
| [MI、逻辑、长线与输出接入](../experiments/stage197/tdcarry/modes/outside/evidence/fdd5bcb7c/controls.json) | 在其他工程只断接入，各改两位。18 个匹配开关中四个原本已含全部变化，另十四个各漏一位 | 14 |
| [P23 复位接入](../experiments/stage197/tdcarry/modes/outside/evidence/a68e31df7/pad.json) | 两个工程中的直接接入和一个 local6 入口各改两位，两路共用一个位置 | 1 |
| [L 片恒使能](../experiments/stage197/tdcarry/modes/outside/evidence/63e64a3d0/enable.json) | 没有外部 CE 线时，撤销 CEMUX=1 清三位，在同类未使用触发器的片上单加此属性置同样三位。原先两位未覆盖完整响应 | 4 |

**三个容易误判的地方：**

- 有七个候选与 M 时钟同时出现，但物理上只有六个入口。[按七个入口估算的检查失败](../experiments/stage197/tdcarry/modes/outside/evidence/a5bddbb33/rejected.json)。多出的一处来自同址 MI，断开对应来源才消失。P23 处相反，[首次估算](../experiments/stage197/tdcarry/modes/outside/evidence/9b2bb5d3d/rejected.json)把另一整段的三个一也当成只有一个一，须把原有段写入和真正受此次断开影响的值分开。
- L 片在接了外部 CE 的探针上切换恒使能，与根本没接这根线的灯不同。不能把两者间的差集当成完整码。去掉 CLK、Q 等末端连接或只省略触发器属性，没有解释剩余四位。[另 36 次撤销端点的对照](../experiments/stage197/tdcarry/modes/outside/evidence/25742ed6e/near-misses.json)有 20 次引发诊断并改变导线，未作独立设置证据。按接线未变且能正反重现的实验，四片各补一位，16 个寄存器站点备选按片共用。
- 实测的两位差集只说明这一路接入的变化，不足以取代其他来源的完整选择字。原有的写零要求仍需保留。没有独立响应的候选、错误归属或缺失声明不能靠缩小镜像差距通过。

[按同一实际来源跨布局复查](../experiments/stage197/tdcarry/modes/outside/evidence/25742ed6e/cross-layout.json)，234 份旧布局中，2,525 次 M 入口、1,125 次所测接线、20 次焊盘复位、1,861 次 L 片恒使能，共 20,478 次位值核对无差；原灯全部 25 个位置均已命中。先前的同址观察参与选题，因此这是交叉核对，不是 234 份新盲题。七稿实际合并与全片余量按[合包](stage-194-eg4-connected.md)另计。

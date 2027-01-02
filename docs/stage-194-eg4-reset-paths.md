# EG4：两级释放之后的 13 个复位端点如何共用一条干线

**原分频灯的 14 个片内 SR 端点，都能沿已核对的选择追到内部源。** P50 的原始低有效按键从输入垫的内部出口进入一个 SR，控制两个同步器；末级 Q 的高有效信号到另外 13 个 SR，控制 23 个计数位和一个灯状态。输出垫复位不在这 14 个端点内。[普通数据的 73 / 88 个端点](stage-194-eg4-divider-routing.md)不因本次接通复位而增加。

2027-01-02 UTC · [判据与复跑](../experiments/stage197/tdroutes/reset/README.md) · Xumi 0.1.0-alpha.1 [`d1bfd340`](https://github.com/DreamZora/xumi/actions/runs/53278589939) · TD 2026.2_SP1，EG4S20NG88 / NA · [原 2,927 位](stage-194-eg4-carry.md#一个包合并逻辑取数焊盘与数据布线)

## 30 处选择有依据，为什么没有一条完整路径？

[首次清点](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/inspect-1.json)只核实 35 处选择中的 30 处。释放网从第二级 Q 出发，第三跳缺一个长线转弯的来源码，**13 条支路全部受影响**。按键网则有三处超出普通逻辑区和一处同码。按接收端累计的跳数不能用来计算去重后的选路资源。

- **先接释放网。** 不扩大原有的局部字段地址，用[手写灯五份同址稿](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/train-2.json)固定四位来源码，[另 22 份布局](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/verify-1.json)均相符。两处同码只在有向图和同网出口指向同一物理导体时使用。按键完整路径还缺两个前驱，虽然其中八个选择可查，但从接收端反追能连续接入的只有最后五个。以该处为明确的观察边界，不把其他三段接到虚构的直通线上。
- **再接按键网。** 复用[专列位移](stage-194-eg4-routing.md#加入五处纯布线位置六跳变为四跳)，以[另一个五稿校准](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/keytrain-1.json)核实长线至短线的九位选择，[31 份同址检查](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/keyverify-1.json)复现同一值。两处转弯的同址结果均未用来推断任意其他站点。输入垫出口至第一根长线的五位选择则由[独立的边界校准](../experiments/stage197/tdroutes/reset/boundary/README.md)确定。补上两处缺口后可以接入先前缺乏连续路径的三段。多出 5 + 9 + 3 × 4 = 26 个实际位置。

## 同一电路和两份器件描述

| 取数范围 | 接通的片内 SR | 沿各支路累计的跳数 | 不重复的选择 | 新增位（其中为 1） | 每稿绝对比较 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [释放网与按键尾段](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/plan-1.json) | 13 路完整，1 路部分 | 78 | 30 | 212（56） | [3,139](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/read-partial.json) |
| [加上按键其余路径](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/plan-2.json) | 14 路完整 | 83 | 35 | 238（66） | [3,165](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/read-2.json) |

[生成器](../experiments/stage197/tdroutes/reset/route.py)只使用校准与原接线；生产进程仅挂载 Xumi、器件、接脚和分频器源码。[独立复查](../experiments/stage197/tdroutes/reset/compare.py)从原接线及校准得出比较位置，按实发的主帧核对，再对账实际站点、导体、网络和所有寄存器的异步控制。12 个 SR 各接两只触发器，另 2 个各接一只。新增 238 个位置全部与原 2,927 位互斥。两组共用原七稿 TD 参考，不是 14 份独立电路。

第二组七稿的 **22,155 次绝对位值比较均无差异**。改变终值、时钟分配、复位值以及撤回时，1,259 个主帧相对原稿的变化集合与 TD 分别相同，依次改变 0、2、49、51、51、2、0 位。两组恢复后各自与原稿字节完全相同。

- [第一次交付](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/native-1.json)和[第二次交付](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/native-2.json)分别禁用共享干线、禁用一条末端支路，以及让复位选择反写进位表的一位，三次均报 `E_IMPLEMENT`，无交付目录。搜索也报告预算用尽，不据此推断其他资源图不可布通。另给每个实际选择分别改错一位并重算 CRC，第二组 35 份错稿均被拒绝。[首版](../experiments/stage197/tdroutes/reset/evidence/f6fa8436/read-1.json)只破坏三处，随后已按同一严格入口核对第一组全部 30 处。
- 每稿另查[52 个复位事件与 12 个终值事件](../experiments/stage197/tdroutes/reset/events.md)。时钟停高、停低时断言均立即有效，放开后前两个上升沿不能计数，第三沿才推进。分别让 27 个状态之一丢失异步断言，两个停钟电平下都在首个事件即检出。复位事件中的两级 D 错接、提前释放分别在第 5 和第 7 项检出；终值事件中的垫使能丢失、数据漏反相分别在第 1 和第 3 项检出。

只验证本次位置和原接法下的选源位与二态行为。入口从 P50 对应的第一根内部导体算起，不能回答垫内部尚未单独切换的连接是否有其他控制；实际路径仍以原用户 PNL 为依据，不意味着独立反解整片。没有新增速度角、异步恢复移除、电气或实板签核。

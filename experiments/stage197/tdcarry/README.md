# EG4 分频灯：从计数反馈查到装入的表

2027-01-02 UTC · 基线 `e1bdf0ca`。沿用[寄存控制](../tdclock/registers.md)、[原生成段](../../stage187/adder.md)与[逐表位置训练](../tdhalves/README.md)。已知原 Xumi 设计默认种子 1 的逻辑连线及表声明；属于配对解释与故障回归，不是盲题。参考 [DS300 图 2-1-3](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS300_Eagle_Datasheet.pdf)中增强逻辑单元的加法结构；[Yosys 的 LSLICE 声明](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/eagle_bb.v)只给接口。按[上游反例](../../../docs/studies/pir-regressions.md)查出口、反相、缺弧和不完全模型。不得从黑盒声明推导任意 RIPPLE 真值。

- 用独立手写 [Verilog](../td/hand_blink.v) 的六个 L 段确定固定掩码，按既有位置规则预测另一列的表字段。低位反相由单独一张 M 表完成；第一段连同这张表产生三个有效和位，后五段各四位，五条专线进位，最后只取和。要核对首段虚脚、低位辅助表、每段的物理入口和出口，不能当作六个相同的四位加法器，也不把无路由条目的专线当作未连接。
- 只把位置、接线和独立校准交给生产。计数状态的期望为 `count == 5_999_999 ? 0 : (count+1) mod 2^23`。正好在终值触发时，普通增量 6,000,000 中为一的十位须清零，其余位保留普通增量。独立检查实际传输中的普通查找表、寄存器前选择和垫内使能，按物理脚逐级求出下一态，覆盖全部 8,388,608 个当前值与两种灯状态。降沿、异步复位与停钟另见[原始事件对照](../tdclock/registers.md#复跑)，不从穷举二态方程推断窗口外时序。
- 对原生观察设计至少要求实现 23 位增量，核对全部 25 张表合计 400 位（24 张 L 子表、1 张 M 子表）。每条链的输入、输出、位序要从交付端实际复查。再加入终值比较、反馈、灯、寄存器和共享时钟；逐步按各自实测范围报告，未生成的外围、选择位及专线配置不得补造成功。对照原始工程的绝对值，改稿另对照所有主帧中的实际变化，恢复须还原原字节。
- 注入丢进位、调换输入或输出位、低位反相错误、终值早一拍、高位少清一位、灯使能与反相错误；若重算校验后读错的真值仍可通过，必须在独立回放中检出。恢复后重读。器件实验限许可内的断网对照；只提交自编程序与汇总。观察包、厂家交付、软件与受限资料不入库，禁止把原位流作为新镜像的外围。

## 原生投影与独立检查

安路对照只在授权的本机隔离环境运行，需要 Python 3.11+、bubblewrap 和 [Actions 53271304150](https://github.com/DreamZora/xumi/actions/runs/53271304150) 的 `pir-linux-x86_64`。KIT 指向该程序和 revision.txt。D、HAND、FIELDS 见[第一轮复跑](feedback.md#在授权的同机离线环境复跑)。STATE 为[寄存控制原件](../tdclock/registers.md#复跑)中带 model、native 和 revision.txt 的生产目录；MOVES 与 EDITS 分别取同一轮 TD 的 route-load 与 reset-load。NEW 是已有私有空目录。

```bash
tool=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.native)
train=(--original "$D" --fields "$FIELDS" --hand "$HAND" --state "$STATE")
"${tool[@]}" --out "$NEW/trained" models "${train[@]}"
"${tool[@]}" --out "$NEW/produced" produce --kit "$KIT" --models "$NEW/trained"
"${tool[@]}" --out "$NEW/checked" audit "${train[@]}" --production "$NEW/produced" \
    --moves "$MOVES" --edits "$EDITS"
```

[观察包](model.py)沿用先前确定的放置、内部引脚和有限功能，不挂载待测传输。由手写对照提供进位模式，按每个普通方程的物理输入顺序展开固定真值，包括未使用的地址脚。Xumi 生产时只挂载该包、[增量器](increment.xum)或[分频灯](divider.xum)及约束。[独立核查](audit.py)从每份实际单元接线计算反馈，再从首份原生传输重读 51 张表，按另一套接线依据（TD 的 PNL）复算。另逐份核对当前寄存位置、控制和相对原稿的整组主帧差。观察边界的 q 不是 23 个器件引脚，固定方程与收缩接线不是通用布局或逐开关编码。

# L 片属性在另一批普通工程中仍能读对吗？

2027-01-02 UTC · 起点 `310d2fcd` · TD 2026.2_SP1（6.2.3.218141）· EG4S20NG88 / NA

## 校准之前固定的复验条件

[旧布局清单](../../../tddata/boards.py)和[逐张表复查](../../../tddata/boards.md)给出了普通工程的样本和位置依据。此次检查的是每个 LSLICE **明写的选择属性**与真实传输值，不用逻辑输出或表内容替代。按原始清单取 234 份自有工程的 PNL、传输与样本记录。用单项控制实验给出的只读 `controls.json`，不挂载其训练原件，不用复验结果修改控制码。各组只挂载本组原件：

| 组 | 输入 | 份数 |
| --- | --- | ---: |
| 已见对照 | 手写灯与导出灯的默认预设、种子 1 | 2 |
| 第一组 | PILOT、OTHERS、RESERVE、FRESH 去掉上述两份 | 52 |
| 第二组 | SERIAL、SWITCHES、SELECTORS、BOUNDARY | 108 |
| 第三组 | ROUTING、OWNERSHIP、SPECIAL | 72 |

这里有同一工程的不同种子、预设与相同布局的可能性，不计为新设计或冻结后独立题。

- [Yosys 的 LSLICE 黑盒](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/eagle_bb.v#L810-L856)列出 MODE、DEMUX、CMIMUX、LSFMUX 和 LSFXMUX 的参数。MODE 加后四组各两路，共九项。参数默认值不证明未声明时的物理写入，不能补默认码。每个位置逐项区分未声明、无校准字段、未见选项、空编码与可比较；同一属性多种选择同码时只能核实值，不能宣称能唯一反解。
- 先核对自有样本的型号、顶层、版本、策略种子、片数与[传输长度和全部校验](../../../td/README.md)。按[五组位移](../../../tddata/sites.md)取每个逻辑块自己的 M0 起点，再按 L 的两个不同位置和有符号相对位置预测，不复用 M1 行交换。汇总各声明出现次数、可核对的位值、错误及首差；同一稿内按物理地址去重，分开统计同值共享和相反要求。首差只公布工程、策略、种子、片序与选择名，不公开位置表、传输或报告原文。
- 按[上游风险](../../../../../docs/studies/pir-regressions.md)复现三种情形：把另一器件误作相同封装，给同一物理位再加相反取值，或改变一个选择位并重算相关校验。传输校验正确时仍要识别错误位。另查定位表中的重复偏移、未声明项和同码项。撤回后重新核对。出现实际首差必须记录并保留所有其他样本，不能删掉错误状态后计算通过率。该检查不证明引脚功能、时序、上板或整片反解。

## 在受控主机复验

需要 Python 3.11+、Linux 的 `bubblewrap` 和 `taskset`。仅使用授权本机已有的离线用户工程，不运行 TD 或 Xumi。ORIGINAL 是[原始布局归档](../../../tddata/boards.md)中的 `tddata` 根目录，保留[位置外推](../../../tddata/sites.md)中的 `labels`、`train-7e3453f5` 和 `package/inventory`。其他归档名称见[入口](__main__.py)里的 `BATCHES`。CONTROLS 是单改实验冻结的私有 `data/controls.json`，每片按属性、选项给出相对同块 M0 第零行的有符号偏移及其值。NEW 必须是尚不存在的私有目录。

```bash
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.modes.history \
    --original "$ORIGINAL" --controls "$CONTROLS" --out "$NEW"
```

[核对器](read.py)在每组独立的离线进程内验证样本标识和全部 1,259 个主帧。没有载入其他组的灯或串口原件，也未挂载用来拟合选择字段的单改样本。只有 M0 的定位按原始控制重做。遇到选择值和实际传输不符时，继续统计剩余记录，完成后命令返回非零。检查 `report.json`：

- `coverage` 覆盖每个 L 位置九个属性槽。只有 `compared` 参与本轮对照。`fields` 和 `options` 分别给出属性和选项的计数；`positions` 统计相同物理片去重后的实际对照位置。
- `values` 是所有受检声明的位数之和。`distinct_bits` 先在每稿中按地址去重再相加；同一位置若多个属性要求相同值计一次 `shared_bits`，要求相反则计一次 `conflicts`。`ambiguous` 表示与声明值相符但还存在另一相容的非空选项。可区分性仅限当前表内的选项。
- `consistent` 只表示所核对的值相同且没有相反的要求。`first` 对每种不符的属性选项列出首个工程与该稿 L 片的序号（从零起算）。原始位置、实际值、程序日志与逐项排错文件仅留在受控主机。

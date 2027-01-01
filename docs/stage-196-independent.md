# 第 196 阶段 · 两份独立物理题的迁移

[公开预登记](../experiments/stage196/README.md)为 `758c20fc`。独立题面、工程、器件事实、故障点及预期在程序实现前封存于 `6e7099379bcc59ed38ec18f25044c715d3c164979f37fbdbfe9f304386e2a308`。冻结 Xumi 0.1.0-alpha.1 的 `43051ffcd529a2b0762adc55377ea27983132b993e6634707b5b2936b585560f` 后，原件以 `a4b39468` 引入，迁移仅按[具名描述](stage-184-description.md)录入数据，不使用转换器。第三轮两题分别判定。

## 从原题到器件目录

| 原件 | 新目录与对应关系 |
| --- | --- |
| [D1 轴编码器](../experiments/stage196/delta/README.md)与[两种封装映射](../experiments/stage196/delta/banks.toml) | [iris](../experiments/stage196/devices/iris/device.toml)、[rye](../experiments/stage196/devices/rye/device.toml)。两个寄存器的原始采样端、复位、时钟与输出均按原名。逻辑脚按 a、b、x、y（小表不含 y），地址按各自的物理顺序；同一地址出现于两站就共同约束该位。两个方向的出口由同一位选通，两个缓冲共用使能。交换接线时使能仍控制物理脚 0。 |
| [P1 双光束执行器](../experiments/stage196/relay/README.md)与[全部路径参数](../experiments/stage196/relay/lattice.toml) | [bramble](../experiments/stage196/devices/bramble/device.toml)直接定义 moth。另四档速度由[单项编辑](../experiments/stage196/profiles.py)只替换修订名和四条开关的 ps 值，不改任何拓扑。前级的逻辑脚是 r0、r1、r2，后级是本地控制、选路信号。三张八行表、两张四行表各占一个位置，固定 I/O 和七个必经采样器不进入可分配池。 |

**同步清零的等价分解。** 冻结版本的上升沿寄存器没有独立同步清零脚。把原采样器写成同坐标的固定二输入函数 `[clear,data] → 0010` 和寄存器，内部导线只有一个去向。有效沿保存 `clear ? 0 : data`，没有额外真值存储、时钟沿、选择位、可用出口或可分配位置。独立读回仍按原子采样器检查。

**时间基准。** [场景模型](stage-189.md)的传播范围须为正。为在同一采样器内表示内部弧，把所有内部采样点相对外部直达钟同移 1 ps，把固定函数的内部段记为 2 ps。原来的时钟到 Q、建立、保持分别为 q、s、h，内部寄存器表记为 q−1、s−1、h+1；在原端口恢复为 `1+(q−1)=q`、`2+(s−1)−1=s`、`1+(h+1)−2=h`。外部钟到采样器的延迟仍为 0，内部 1 ps 不能再加到业务时限。D1 的焊盘占 1 ps，其余线段补足 5～10 ps。P1 末段硬连的 10 ps 与固定函数合计 12 ps，主路径为 `9+10+20+开关+20+12+9=80+开关`，两端的建立预算分别复算。

**两处必须保留的区分。** D1 冲突稿把小表行 7 也放在位 5，既与大表冲突，也产生小表内部别名；仅报内部别名没有定位跨站两行。P1 要单删东向边的最小延迟。当前早晚表以一对正整数为单位，不能单独声明“只知最大值”；输入保留单个原最大值，若在读表时拒绝，按缺少这项表达能力计失败，不删除整条边、更不补零。其余完整角、收紧周期和恢复独立执行。

## 在 Actions 取证

手动运行 `validation=196`。配对作业解包两份 Linux x86-64 程序，宿主 Python 3.11+、bubblewrap 运行：

```sh
python3 -B -m experiments.stage196 "$XUMI" --jit "$JIT" --out "$OUT/196"
```

每次物理调用仅挂载本题的 `work/`、程序和运行库。提供源声明和交接编制包时分开目录。每一稿均启用新进程，使用冻结程序原有搜索上限，不另调求解器。行为回放分别显式选解释器、ORC；物理交付各跑种子 1、7、41。另进程从镜像和原题独立读回，通过后才与位置、实际候选、最差端点和报告核对。

从作业附件 `paired-196-<尝试序号>` 的 `196/summary.json` 看各题的 `first_failure` 和逐项结果。失败返回非零，仍保留其他项目和两套程序的证据。按案例路径打开 `command.json`、`work/` 的实际输入与产物、`process.json` 及 `check.json`。有镜像时，`work/out/reader.json` 是独立读回原始记录；诊断复核在 `explain/`。复跑原错误时复制该稿输入至空目录，不带已有 `out/`，按 `command.json` 复用同一参数；按题面撤回单项编辑后，对照相应恢复稿。缺少前置交付的读回或位翻转记为 `not_run`，不能凭未发布镜像推断故障检出。

这两题是数字模型。结果不用于判断实器件支持、厂家性能或实板行为。若必须修改冻结程序，保留本轮首差，原题以后只作回归。

## 首轮：两份工程均未交付镜像

[Actions 53183405584](https://github.com/DreamZora/xumi/actions/runs/53183405584)，实际检出 `81804ece64ef970ffe01c2ccdf40e1365da76a3594fdddd1bd142088de36206c`，物理程序与冻结点相同。[首差摘要](../experiments/stage196/evidence/53183405584/summary.json) · [完整附件](../experiments/stage196/evidence/53183405584/paired.tar.xz)（含两套程序的包回执、原始 `196/summary.json`、命令、逐项输入与诊断）。

| 工程 | 每套通过 / 失败 / 未测 | 最先发生的偏差 |
| --- | --- | --- |
| D1 | 48 / 66 / 9 | `delta/iris/1/base` 报 `E_IMPLEMENT`，首个 compact 映射在 palm 上重复申请资源 10。两款目标合计 63 次未找到通过检查的映射。其余 3 次是冲突稿：只指出 shallow 行 7 别名偏移 5，没有定位两个站点。缺原生镜像，不能做错序、翻位复验。 |
| P1 | 28 / 295 / 15 | `relay/lock` 在 `bench.xumt:3:11` 报 `E_TIMING_TARGET`。原题误用普通输入声明来约束同步复位。全部 295 次失败止于这里；既未比较九档，也无法核对锁定换档和镜像故障。 |

普通版与静态 ORC 版的上述计数逐项相同。D1 的 272 个事件中，同宽错接使第 12 个事件的 `warning` 提前从 0 变成 1，第 13 个事件漏报指定脉冲。P1 的 78 个事件中，第 8 个事件错发音调。这些是源级仿真检查；两套程序从实际交付镜像完成的回放均为 0。

### P1 复测：只改同步复位的约束关键字

[原稿](../experiments/stage196/relay/bench.xumt)保留不动，`relay/original-reset` 重放原始建锁失败并核对 `E_TIMING_TARGET`、`beam_relay.rst` 和 `bench.xumt`。按[同步复位预算](stage-63.md)，[复测入口](../experiments/stage196/profiles.py)在工作副本把 `input rst relative` 改为 `reset rst relative`；参考仍是 clk 上升沿，最小 10 ps、最大 20 ps。复测另记一次拒绝检查；若建锁成功，三个种子的 `locked-restored` 恢复项也会分别执行。首轮未通过的结果单列。

## 同一冻结程序的复测：建锁恢复，仍无可交付映射

[Actions 53185119443](https://github.com/DreamZora/xumi/actions/runs/53185119443) 检出 `7bb95e54d96feedf31ddea7d10f51c7a0428564a41b043070b9b1826196c1be5`。程序仍为 `43051ffc` 的冻结实现。见[首差和两套计数](../experiments/stage196/evidence/53185119443/summary.json)及[原始附件](../experiments/stage196/evidence/53185119443/paired.tar.xz)。

- D1 每套仍为 48 通过、66 失败、9 未测。首差和跨站别名定位缺口与首轮相同。
- P1 每套 33 通过、297 失败、12 未测。相对首轮，新增原稿拒绝检查，建锁从失败转为通过，三个种子的锁定换档拒绝从未测转为通过，同时新增三个恢复实现。两次运行各自保留原分母。
- 首次失败在 `relay/1/inherited`。compact 试图把需要六根不同信号的两单元放在只有三根输入线的 mica 和 cinder 上。共 243 次未取得通过检查的映射，包括完整角、收紧时限和恢复。其余 54 次在读表时拒绝单元素数组，每种子九档各有两份缺弧稿。没有走到按单侧已知延迟淘汰方案的步骤。
- 两套程序均没有可供独立读回的镜像。D1、P1 的本轮独立迁移均未通过；之后的修复只能用这两题作公开回归。

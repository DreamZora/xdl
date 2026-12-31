# 12f 采样与断言

[批处理电路](../experiments/round3/batches/Batch.xum)的 685 拍正常轨迹没有误报，八个源码故障全部命中逐引脚首差。[验证库](../xumi_tools/observe/__init__.py)运行在 Python 侧，适用于单钟、同步高有效复位的有限轨迹。它没有改变 Xumi、仿真输出、寄存器或时延。

[登记输入和预期](../experiments/stage12f/README.md)见 `b2f98c2`，采样与进展检查见 `6196010`，补充的异常互斥反例与复位策略见 `aeb4acd` 和 `d372288`。[结果](../experiments/stage12f/results.json)在 `f426401`，含编译器、源码和输入摘要、各次首差及未命中的检查。沿用 `f3d6050` 的公开工程作为回归，不新增未见样本。

## 怎样接入

从仓库根用 Python 3.10+ 标准库导入。先用调用方的读入器校验整条轨迹的序号、接口、位宽、长度与完成记录。每行按 `(输入, 沿后输出, 沿前输出)` 传入，实测和预期使用同一激励。每次重放新建检查对象。例如下列检查适用于带批尾位、无效时数据归零的输出槽。

```python
from xumi_tools.observe import Completion, Stream, points

def check_output(actual, expected):
    output = Stream("valid_out", "ready_out", ("word_out",))
    done = Completion("done", "pulse")
    for p in points(actual, expected, reset="rst"):
        give = output.step(p)
        p.match("word", ("word_out",), valid="valid_out", inactive="zero")
        tail = (p.observed["word_out"] >> 17) & 1
        done.step(p, give & tail)
    return output.delivered, done.triggers
```

- [采样与字段](../xumi_tools/observe/points.py)从第 1 拍开始，先沿前再沿后。仅首个复位沿前不计分。后续复位沿前仍可见旧状态。每次 `match` 都核对有效位，字段无效时可选与参考比较、归零或明确忽略。容量、许可等组合信号可无条件核对。`Difference.key` 保留拍号、相位、字段、预期与实值。`rule` 指明失败的检查。字段缺失和输入不合法不能计作检出。
- [交付与完成](../xumi_tools/observe/temporal.py)分别检查。沿前有效、就绪且未复位才交付。受阻时保存有效位和载荷，在本沿后与下一沿前均检查。复位取消旧承诺。`reset_valid` 默认 0，允许按工程合同改成 1。完成触发由调用方从沿前交付计算。`pulse` 允许相邻两个触发使电平连续为 1，`sticky` 保持到复位。二者均检查复位沿后。
- `Drain(bound)` 按工程声明的单位记账。每个非复位沿调用一次 `step(sample, credit=..., debit=..., premise=...)`，先扣旧项再加新项，复位调用 `cancel()`。有余额、无新增且前提连续成立时才计时，前提中断只重启计时。到第 `bound` 个合格沿仍有余额才报超时。用 `report()` 查看实际启动、完成、取消和剩余量。验收须按场景检查覆盖，单凭没有异常不能判为通过。
- `known(field, width)` 接受 `--events --known-bits` 的 `value` 和 `known`。未知位置的数值位应为 0。差异按丢失已知位、额外已知位、两侧都已知但数值不同分成三个互斥掩码。整口 `null` 不含足够信息。

[工程绑定](../experiments/stage12f/bindings.py)决定字段、批尾、计量单位及前提，不读取故障名和首差表。[运行程序](../experiments/stage12f/__main__.py)只给编译器送激励，改动临时源文件后从复位重放。先用旧的全引脚比较器和独立模型确定首差，再单独运行具名断言。部分字段仍需要同一独立模型提供预期。断言命中和全引脚命中不能算作两份独立证据。注入处由试验记录，实际诊断从观察点出发，可结合 [12b 追踪](stage-12b.md)分析上游。

## 八个故障

[原直接绑定](../experiments/round3/batches/FIRST.md)误把 `done` 当作保持至复位的完成位，在正常第 9 拍沿后要求 1，实际脉冲已降为 0。下表旧策略指随后改用外部脉冲检查的版本。本次重新执行了两种旧绑定。新绑定对下表的相位、字段和数值都与独立判据一致。

| 故障 | 首差 | 预期 → 实值 | 旧脉冲策略 |
| --- | --- | --- | --- |
| 忽略许可 | 2 沿前 `part_ready` | 0 → 1 | 2 沿后才报 |
| 标签低位颠倒 | 2 沿后 `part_tag` | 5 → 4 | 同时 |
| 错过低字节 | 4 沿后 `partial` | 92 → 0 | 同时 |
| 无效期泄漏 | 5 沿后 `partial` | 0 → 92 | 漏报 |
| 受阻撤回 | 5 沿后 `valid_out` | 1 → 0 | 同时 |
| 短字高位污染 | 7 沿后 `word_out` | 1507420 → 1572700 | 同时 |
| 受阻批尾提前完成 | 16 沿后 `done` | 0 → 1 | 同时 |
| 复位产生完成 | 1 沿后 `done` | 0 → 1 | 2 沿前才报 |

[独立前缀审计](../experiments/round3/batches/oracle.py)核对 294 字接受、292 字交付和 2 字取消。101 个批尾完成，147 拍输出受阻，其中 36 拍为批尾，复位取消一次受阻。半字无效的 943 个观察点均检查归零。428 字节中释放 427，复位取消 1。另有一个低字节已释放但尚未拼成整字，在复位时丢弃，不重复扣账。

只对未释放字节要求连续许可、下游就绪且无新增时两拍内排空。576 拍不满足前提，92 次启动、89 次中断、3 次排空。实际连续等待最多 1 拍，两拍极限未触发。按前缀截到第 1、2、3、9、17 拍分别为从未触发、有待办、前提不满足、观察到排空、复位取消。恰好两拍、超时、未完成和非法同沿直通由[独立单测](../experiments/stage12f/test_observe.py)覆盖。

## 跨工程复查与决定

| 工程 | 观察结果 | 留在工程的决定 |
| --- | --- | --- |
| [N3 卷积写回](../experiments/conv/oracle.py) | 6,770 拍，525 次交付、453 次受阻，受阻复位取消 16 个待写字，完成保持 3 次。54 次排空中最长 16 拍。另跑 2,236 拍混合层，受阻期间覆盖、取消预留、地址错位和提前完成分别在 125、226、2,223、2,224 拍沿后命中 | 写回检查还观察输入就绪和发布标记，仍漏报乘法尾块污染。增加 `launch` 与操作数检查后在 107 拍沿后命中 `a_tile`，从 4/5 到 5/5。有效字数量由矩阵边界确定 |
| [IrqCore32](../experiments/interrupts/local.py) | 767 拍，24 次请求停顿、12 次中断、3 次同步异常、1 次复位取消入口。四项全中。退休重叠在 36 拍沿后已发生，旧检查在 37 拍沿前才报。交换字段、撤回请求、丢失字节偏移分别出现在 37 拍沿后、240 拍沿前、474 拍沿后 | 两侧都查互斥。只按沿前事件计数，沿后查 `mepc`、`mcause`、`mtval`。复位后立即提出取指，允许请求有效位为 1 |
| [读新值 RAM](../experiments/stage8b/storage/oracle.py) | 114 拍、228 个显式事件。计分 215 个全已知、10 个部分已知、2 个全未知观察点。第 3 拍沿后应得 `value=known=0x55`。改数据、丢失掩码位、增加掩码位分别得到 `changed=1`、`lost=1`、`gained=2` | 三次源码修改在第 6 个事件即检出。默认整口输出分别到第 8、8、9 拍沿后才有差异。有效地址和读写冲突行为由存储合同决定 |

[F04、F05、F10、F13、F19](language-feedback.md)保留为外部检查和既有逐位接口。不推断无限背压下的进展、不可观测的响应归属或错误根因。新检查本轮只在解释器轨迹上验证，未测多钟、异步复位、形式证明、硬件回放及运行开销。旧批处理短测另用解释器和 ORC 核对显式电路与三个组件版本，未重做综合。

## 从仓库根复测

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/stage12f -t .
python3 -m experiments.stage12f --compiler target/release/xumi --verify --json target/12f.json
```

归档用 Python 3.14.4 和 XDL 0.6.0。11 项单测与归档检查通过。另跑第一、二轮监测、第二轮逐位检查和第三轮批处理原有测试，共 33 项通过。`--verify` 复测四组并核对源码、激励、覆盖和首差，另列编译器摘要变化。旧版双引擎短测见[重放入口](../experiments/round3/batches/README.md#从仓库根复测)。

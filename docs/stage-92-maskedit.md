# 第 92 阶段　掩码寄存器独立修改

**两份独立 AI 首稿都能正确处理部分未知位。** 在 W=8 的复用稿中，Yosys 把逐位选择提取成触发器使能，导出的 Verilog 在使能为 X 时会保持旧值。四种输出都出现同一偏差。已证实综合前与综合后的二态转移正确。要检查未知位，优先看原始输出。复核综合网表时，可在写出仿真副本前执行 `dffunmap`，本例恢复了全部 722 个观测点。

## 独立作答与复查

[改进候选](../experiments/stage92/mask/optimization/std/XMaskMerge.xdl)冻结于 `4cb40083`。随后在 `45d70f81` 先提交[题面](../experiments/stage92/maskedit/task.md)、[同一模板](../experiments/stage92/maskedit/PatchRegister.xdl.in)、[独立判据](../experiments/stage92/maskedit/__init__.py)及[向量摘要](../experiments/stage92/maskedit/vectors.json)。两名新代理不继承原会话，分别作答。双方均可读题面中的模块合同和通用语法，不能查看库实现、判据或另一份答案。先提交首稿，再分别编译两种位宽，可自行修订一次。独立回放在交卷后进行。

| 稿件 | 首稿 | 终稿记录 | 调用方行数 | 首次展开 |
| --- | --- | --- | ---: | --- |
| [手写](../experiments/stage92/maskedit/manual/PatchRegister.xdl) | `bd8ab41e` | [沿用首稿](../experiments/stage92/maskedit/manual/note.md) `70d5f511` | 18 | [两档成功](../experiments/stage92/maskedit/manual/first.txt)，无诊断 |
| [复用](../experiments/stage92/maskedit/reuse/PatchRegister.xdl) | `4a4c4c64` | [沿用首稿](../experiments/stage92/maskedit/reuse/note.md) `6424f47a` | 16 | [两档成功](../experiments/stage92/maskedit/reuse/first.txt)，W=65 有一次验证范围提醒 |

首稿和终稿逐字节相同，每份只计一次。原始命令、诊断均为仓库相对路径。手写日志展示件仅移除末尾空行，检查时还原该换行后与 `70d5f511` 逐字节比较。用同一程序重建，分别核对首次导出 IR 的 SHA-256。行数排除了空行和整行注释，不含库实现。每组只有一次作答，无法判断何者让人或 AI 更快。

手写稿在屏蔽后的两项之外保留 `stored & data`，防止新旧同为 1 且掩码未知时丢失确定位。复用稿使用 `patch.merged` 和 `patch.changed`。两者都在上升沿同步更新，复位优先。空闲时保持原字、清掉变化回执。源码映射逐一反查寄存器、输出以及手写中间量或实例输入在 Xumi 和双 RTL 中的位置。复用稿另核对来源摘要、第 12 行的三个实参及两个返回值各自驱动的寄存器。

## 逐沿判据

对每个旧位、输入位和掩码位分别枚举未知位可能取值。若确定保持旧位，即使该位未知也没有变化。若至少一位确定改变，回执为 1。全都确定不变时为 0，其余为未知。两个位宽分别命中全部 27 种单个位的三态组合。下表的回执计数只含实际写入，另有每档 9 拍复位、35 拍空闲。

| W | 沿前与沿后事件 | 回执 0 | 回执 1 | 回执 X | 至少一个未知掩码位下新旧相同且确定的写入 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 8 | 722 | 43 | 163 | 111 | 63 |
| 65 | 1,292 | 91 | 348 | 163 | 240 |

每稿 2,014 个事件，含首次复位前的未知输出。[解释器观察模块](../experiments/stage92/maskedit/Observe.xum)用从未写入的 RAM 产生 X，逐事件核对注入后的实际数据和掩码。硬件回放直接向原端口注入 X，不综合观察模块。解释器和原始 Verilog、SystemVerilog、字级 RTLIL、门级 RTLIL 均符合预期。RTLIL 经 Yosys 转写为 Verilog 后回放。

## 为什么只有部分综合网表出现偏差

复用 W=8 时，四路通用综合网表中都查到 8 个 `$_SDFFE_PP0P_`。逐一核对了数据位、输出位、时钟、同步复位和使能驱动。Yosys 0.52 将每个位的选择与写使能合并，写出的过程赋值等效于下面的形式。

```verilog
always @(posedge clk)
    if (rst) stored[i] <= 1'b0;
    else if (apply & mask[i]) stored[i] <= data[i];
```

条件为 X 时，过程赋值跳过更新。原始选择表达式会保留新旧相同的位、把其余位标为未知。第 4 拍沿后即事件 8，旧值为 `10101010`，新值全 1，掩码全 X。正确值为 `1x1x1x1x`，导出模型给出 `10101010`。第 23 拍沿后即事件 46，数据与掩码已确定，变化回执仍受早前状态影响，应为 X，得到 0。word 共 270 个事件、changed 共 30 个事件不同，两者合并去重为 280 个事件。仅把独立模型的未知使能改成保持，即能重现完整错误轨迹，见[离线对照](../experiments/stage92/maskedit/test_maskedit.py)。

| 同一设计的回放步骤 | 复用 W=8 每种输出的差异事件 | 手写两档及复用 W=65 |
| --- | ---: | ---: |
| `synth -flatten -noabc` | 280 | 0 |
| 上述结果再做 `abc -fast; clean` | 280 | 0 |
| 通用综合后 `dffunmap` 直接写出 | 0 | 0 |
| ABC 后 `dffunmap` 直接写出 | 0 | 0 |
| 显式禁止使能提取 | 0 | 0 |
| 禁止提取，再做 `abc -fast; clean` | 0 | 0 |

优先保存原始网表和实际成本，另出一份四态仿真副本。用 `dffunmap; write_verilog -noattr replay.v` 展开同步复位和使能，两步之间不要插入可能重新提取使能的优化。若从头生成对照，可在 `proc` 后使用 `flatten; opt -nodffe -nosdff; techmap; opt -nodffe -nosdff; clean`。实测确认这一路没有触发器使能脚，两种 RTLIL 原有的同步复位仍可保留。结论仅覆盖这两份电路和已测轨迹。

[硬件脚本](../experiments/stage92/maskedit/hardware.py)对两份答卷、两档位宽、四种输出及六个阶段分别执行二态 SAT，共 96 次通过。用任意旧 word 和任意二态输入检验一次上升沿后的 word、changed，参考寄存器在第一步采样，第二步比较。该证明不涉及未知位。通用综合的组合单元数在手写 W=8、65 分别为 73、586，复用为 33、521。ABC 后两稿均为 32、260。触发器都为 W+1。没有据此推断物理面积或频率。

## 复测

下列命令按[第 92 阶段的独立检出步骤](stage-92.md#复测)在 `b661e4ba` 中运行，使用当时的 XDL 程序和 `.xdl` 库索引。

[归档和检查程序](../experiments/stage92/maskedit/results.json)提交 `92d9daa0`。从仓库根运行，需要含以上提交的完整 Git 历史、Python 3.11+、Yosys 0.52 及 ABC、Icarus 12.0 和记录中的程序。可传 `--compiler` 指定另一份可执行文件，仍须匹配首次 IR 摘要及其余全部结果。复测保留并核对两个有偏差的网表阶段。

```sh
python3 -m unittest discover -s experiments/stage92/maskedit -t .
python3 -m experiments.stage92.maskedit --compiler target/stage92/post/release/xdl
```

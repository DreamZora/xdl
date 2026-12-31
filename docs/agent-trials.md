# 三次 Xumi 代理作答与独立验收

第四阶段用三道小题试运行[代理迭代评估流程](ai-engineering.md#用一次修改检验流程)。三份首稿在两种 RTL 下均通过。只采了三个答案，每种 RTL 重放相同源码。样本量不足以估计模型在一般硬件任务上的正确率，也没有失败后的真实二次尝试可用于估计修复收益。

## 复现

在仓库根运行。重放需要 Python 3.10+、Icarus 的 `iverilog` 和 `vvp`。测试评分逻辑和打印任务只需 Python。最后一条在 Linux 上固定 CPU，其他平台可省略 `taskset -c 2`。

```sh
python3 -m unittest experiments.agent_trials.test_trials
python3 -m experiments.agent_trials --prompt diagnostic
python3 -m experiments.agent_trials --target sv
python3 -m experiments.agent_trials --target v
taskset -c 2 python3 -m experiments.agent_trials.measure
```

用 `--prompt generate` 或 `--prompt behavior` 查看另两题。以 `--answers 目录` 重放其他提交，文件名为 `任务名.1.xum`，首次失败后最多再读一份 `任务名.2.xum`。程序按初稿、可选修复稿逐题列出结果，任何任务最终未通过都以非零退出。重放无需模型服务。

## 取样与结果

先在 `cc18bf5981a1` 冻结[共用语法速查与预算](../experiments/agent_trials/briefing.txt)、题面、[独立向量](../experiments/agent_trials/cases.py)及[评分逻辑](../experiments/agent_trials/__main__.py)，再把三份首稿原样存入 `87382af5955c`。每题分别新建一个不继承会话历史的 Codex 子代理，均采用本次会话默认 GPT-6 系列配置。每个代理只能看共用说明及自己的题面，修复题附带原件与真实首个故障。约定不查资料、不运行工具、不再委派，每版最多 32 行完整源码。首稿失败时才允许根据第一条故障再答一次。模型精确服务修订、纯推理时间和输入输出 token 用量不可观测。

| 题面与首稿 | 独立验收方法 | 每种 RTL 样本 | 首次 SV 验收耗时 | 调度至首次通过约耗时 |
| --- | --- | ---: | ---: | ---: |
| [从零生成](../experiments/agent_trials/generate.txt) · [饱和累加](../experiments/agent_trials/answers/generate.1.xdl) | 无界整数累计，按上限钳位，检查恰好达到上限、溢出后保持、禁用及复位 | 420 | 154.656 ms | 40 s |
| [诊断修复](../experiments/agent_trials/diagnostic.txt) · [平均值向上取整](../experiments/agent_trials/answers/diagnostic.1.xdl) | 无界整数除法，1、4 位穷举，8、65 位边界值两两组合 | 332 | 93.322 ms | 35 s |
| [行为修复](../experiments/agent_trials/behavior.txt) · [单槽队列](../experiments/agent_trials/answers/behavior.1.xdl) | 按沿前握手从列表取出或追加，沿后核对状态，覆盖满时同拍出入、阻塞、排空与中途复位 | 436 | 126.204 ms | 46 s |

每题按 `W=1、4、8、65` 检查，8 位使用默认参数。先核对 Xumi 编译、接口和时钟，再单独用 `-g2012` 或 `-g2001` 检查设计，并用同一 SystemVerilog 测试台运行 Icarus。时序向量先核对沿前数据，再比较沿后结果，首次复位前不假定寄存器初态。固定随机种子 8。每种 RTL 均覆盖 12 份特化、1,188 个样本。

两种 RTL 各自首稿编译通过 3/3，首稿行为通过 3/3，允许一次反馈后的累计通过仍为 3/3。额外模型调用、超时、工具故障和缺交均为 0。`compiled` 统计全部宽度已通过 Xumi 编译与接口检查的任务。`behavior` 只接收仿真器以预期退出码返回的样本失配。缺交、超时和工具故障各自记为 `not_run`、`timeout` 和 `tool_error`，都保留在总题数中。这里没有调用形式求解器。

最后一列按每次准备发题前至该题首次评分结束的墙钟读数取整，含题面传递、代理调度、答案保存和评分。两题存在并发，这列不能相加或据此推断推理速度。首次验收列是保存后从内存源码进入评分函数起，经过编译、向量构造、写盘、Icarus 编译和运行至通过的单次耗时。

## 其他路径的交叉重放

在两种 RTL 的评分完成后，将三份冻结首稿送入以下三条路径。每条路径的 12 份特化、1,188 个样本均通过。原单槽队列同时收发时丢数据的反例，在两条网表路径均于样本 3 检出，在本机模型于事件 8 检出，三处都对应第三拍上升沿后的 `valid_out`。这些重放没有产生额外模型答案。

```sh
python3 -m experiments.agent_trials --target rtlil
python3 -m experiments.agent_trials --target gates
python3 -m experiments.agent_trials --target native
```

前两条用 Yosys 综合后送入相同的 Icarus 测试台。最后一条使用 [Clang 二态本机模型](native.md)，要求 Linux 和支持 C23 `_BitInt` 的 Clang。未支持的设计会标为 `unsupported`。

## 配对重放与反例

[配对脚本](../experiments/agent_trials/measure.py)在 Linux x86-64、Ryzen 9 7945HX、Python 3.14.4、Icarus 12.0 上执行。每题交替以 `sv` 和 `v` 先行，共 6 对，使用同一 Python 进程，外部工具每次新启动。下表为每次验证该题全部四种宽度的毫秒数，计时范围与首次验收相同。重放发生在其他开发任务并行期间，数据用于观察等待时间和波动。

| 任务 | 格式 | 六次重放耗时（ms） | 中位数（ms） |
| --- | --- | --- | ---: |
| 生成 | SV | 131.646、113.755、111.118、130.907、132.298、124.298 | 127.603 |
| 生成 | V | 127.203、126.996、123.646、126.738、130.132、132.319 | 127.100 |
| 诊断 | SV | 119.671、131.253、127.301、112.513、110.988、108.892 | 116.092 |
| 诊断 | V | 107.076、122.925、118.366、125.853、107.498、124.744 | 120.645 |
| 行为 | SV | 110.680、121.353、133.933、147.129、134.118、141.976 | 134.025 |
| 行为 | V | 129.748、122.922、114.118、127.912、140.550、136.635 | 128.830 |

重放前先核对反例。移除累加器溢出标志的保持逻辑，两种格式都在 1 位样本 5 报错。原平均值模块在 1 位第 3 行第 15 列报 `E_RANGE`。原队列在 1 位样本 3 同时出入时错误拉低 `valid_out`。反例和重复计时没有计入模型作答次数。

## 6a 新增六题与两组反馈

在 `11081893af20` 固定[题面、独立预期](../experiments/stage6a/trials/cases.py)与已有的[作答预算](../experiments/agent_trials/briefing.txt)。每组按生成、编译诊断修复和行为修复各出两题。每题独立启动一个无历史的默认模型代理，保留原始回答。限 32 行，不用工具，不提供隐藏向量。修复题附带对应流程在 W=1 的原始故障。首次作答失败时，才将首个故障交回同一代理再答一次。未更换模型配置。精确服务修订与 token 用量不可见。

[评分器](../experiments/stage6a/trials/__main__.py)先查模块名、接口、时钟、复位和 1、4、默认 8、65 四个位宽。原流程使用 Python 前端及 SV + Icarus。候选流程使用 Rust CLI 的 IR 和解释器。两条路径都对照独立期望，状态电路从复位开始，握手题分别检查沿前和沿后。下表列出首稿通过情况。工具毫秒数来自首次评分，包含四种配置的接口校验、激励准备、编译与重放，遇到错误提前停止。

| 题目 | 每组样本 | 原流程首稿 / ms | 解释器首稿 / ms |
| --- | ---: | --- | --- |
| 加权平均，半数向偶数舍入 | 5,562 | 通过 / 82.006 | 通过 / 91.263 |
| 相邻项配对求和，允许背压 | 568 | 通过 / 62.191 | 编译失败 / 1.670 |
| 修复带借位减法 | 844 | 通过 / 54.040 | 通过 / 18.683 |
| 修复双向移位的最小位宽 | 568 | 通过 / 52.231 | 通过 / 20.679 |
| 比较补码大小与绝对差 | 422 | 通过 / 45.804 | 通过 / 14.982 |
| 修复双出口独立消费 | 568 | 通过 / 57.950 | 通过 / 22.249 |

- [原流程记录](../experiments/stage6a/trials/answers/rtl/timings.json)中 6/6 首次编译和行为均通过。[解释器记录](../experiments/stage6a/trials/answers/sim/timings.json)中首次编译及行为均通过 5/6，一次反馈后累计通过 6/6。每组最终覆盖 24 组配置、8,532 个样本。另用对方流程重放同一批答稿，首稿与修复稿的判断完全一致。
- 解释器组的 [PairSum 首稿](../experiments/stage6a/trials/answers/sim/generate_pairs.1.xdl)使用了保留字 `accept`。第 8 行第 9 列报 `E_NAME`。原代理收到诊断后将局部名改为 `take_data`，[第二稿](../experiments/stage6a/trials/answers/sim/generate_pairs.2.xdl)通过，工具用时 19.867 ms。原始首稿有意保留错误。以后可在编辑器和代理速查中提示保留字，尤其是容易用作握手信号的名字。
- 共 12 份独立首稿、1 份修复稿。两种计时记录分别以毫秒和整秒记录调度至观察到回复的间隔，包含调度延迟。两组各题均只采样一次，且唯一一次反馈用于修复命名问题。目前无法据此估计模型正确率差异、修复行为错误的收益或纯推理速度。交叉重放不增加作答次数。工具等待时间的配对比较见 [Fifo2 短测](stage-6a.md#从编辑到短测结果)。

从根目录执行下列命令即可复查，不调用模型。第二个循环对调审核流程。

```sh
for flow in rtl sim; do
    python3 -m experiments.stage6a.trials --flow "$flow"
done
for flow in rtl sim; do
    if [ "$flow" = rtl ]; then other=sim; else other=rtl; fi
    python3 -m experiments.stage6a.trials --flow "$flow" --answers "experiments/stage6a/trials/answers/$other"
done
```

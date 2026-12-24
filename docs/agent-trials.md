# 三次 XDL 代理作答与独立验收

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

用 `--prompt generate` 或 `--prompt behavior` 查看另两题。以 `--answers 目录` 重放其他提交，文件名为 `任务名.1.xdl`，首次失败后最多再读一份 `任务名.2.xdl`。程序按初稿、可选修复稿逐题列出结果，任何任务最终未通过都以非零退出。重放无需模型服务。

## 取样与结果

先在 `308727c` 冻结[共用语法速查与预算](../experiments/agent_trials/briefing.txt)、题面、[独立向量](../experiments/agent_trials/cases.py)及[评分逻辑](../experiments/agent_trials/__main__.py)，再把三份首稿原样存入 `0a3bd99`。每题分别新建一个不继承会话历史的 Codex 子代理，均采用本次会话默认 GPT-6 系列配置。每个代理只能看共用说明及自己的题面，修复题附带原件与真实首个故障。约定不查资料、不运行工具、不再委派，每版最多 32 行完整源码。首稿失败时才允许根据第一条故障再答一次。模型精确服务修订、纯推理时间和输入输出 token 用量不可观测。

| 题面与首稿 | 独立验收方法 | 每种 RTL 样本 | 首次 SV 验收耗时 | 调度至首次通过约耗时 |
| --- | --- | ---: | ---: | ---: |
| [从零生成](../experiments/agent_trials/generate.txt) · [饱和累加](../experiments/agent_trials/answers/generate.1.xdl) | 无界整数累计，按上限钳位，检查恰好达到上限、溢出后保持、禁用及复位 | 420 | 154.656 ms | 40 s |
| [诊断修复](../experiments/agent_trials/diagnostic.txt) · [平均值向上取整](../experiments/agent_trials/answers/diagnostic.1.xdl) | 无界整数除法，1、4 位穷举，8、65 位边界值两两组合 | 332 | 93.322 ms | 35 s |
| [行为修复](../experiments/agent_trials/behavior.txt) · [单槽队列](../experiments/agent_trials/answers/behavior.1.xdl) | 按沿前握手从列表取出或追加，沿后核对状态，覆盖满时同拍出入、阻塞、排空与中途复位 | 436 | 126.204 ms | 46 s |

每题按 `W=1、4、8、65` 检查，8 位使用默认参数。先核对 XDL 编译、接口和时钟，再单独用 `-g2012` 或 `-g2001` 检查设计，并用同一 SystemVerilog 测试台运行 Icarus。时序向量先核对沿前数据，再比较沿后结果，首次复位前不假定寄存器初态。固定随机种子 8。每种 RTL 均覆盖 12 份特化、1,188 个样本。

两种 RTL 各自首稿编译通过 3/3，首稿行为通过 3/3，允许一次反馈后的累计通过仍为 3/3。额外模型调用、超时、工具故障和缺交均为 0。`compiled` 统计全部宽度已通过 XDL 编译与接口检查的任务。`behavior` 只接收仿真器以预期退出码返回的样本失配。缺交、超时和工具故障各自记为 `not_run`、`timeout` 和 `tool_error`，都保留在总题数中。这里没有调用形式求解器。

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

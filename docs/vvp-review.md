# N4b 中断重试的 vvp 故障复核

**历史 SIGSEGV 仍无法归因。** 固定同一份本次编译的 `sim` 和输入后，8 MiB 栈可以跑完整个工程。调整到 128 MiB 对本次工作负载没有改变功能结果。两种栈限额下以及复原旧管道的运行中，直接观察到的最大栈映射均为 136 KiB。已有证据排除了“当前相同输入必定需要超过 8 MiB 的栈”这一解释。历史失败没有调用栈或当时的运行监测，无法据此排除当时存在的偶发因素。

## 哪些证据相同

- [N4b 当时的记录](../experiments/n4b/hardware/README.md#完整回放)中，`irq_retry` 的 SV 综合后路径曾由 vvp 12.0 报 SIGSEGV，栈软限额从 8 MiB 调到 128 MiB 后成功。[第 18 阶段](stage-18.md#合并回归)用 8 MiB 再测也成功。两份归档都来自成功运行。
- 逐项比较[原归档](../experiments/n4b/hardware/results.json)和[第 18 阶段记录](../experiments/stage18/n4b.json)。该配置的 `trace` 与 `results.sv` 全字段一致。原 XDL 编译器摘要前缀是 `c79b03065c59`，本次按第 18 阶段固定为 `e35db8f04960`。重新生成固件，按原审计和综合流程核对源、镜像、输入、端口、映射及门分组反展开。
- 实际送进 Icarus 的是从 `cells.json` 分组再反展开核对后的 `compact.v`。它有 5,789 组，核对 123,827 个原语及 32,768 个初始化位。`netlist.v` 是另一个导出物。固定测试台逐拍检查 174 个输出引脚、每次 1,694 位，除复位前无定义的第一处外核对沿前、沿后。9,722 拍固件执行和 1,024 拍扫描合计 21,491 处观察。
- [冻结程序](../experiments/vvp_review/freeze.py)用 `iverilog -g2001 -s tb -o sim compact.v tb.v` 只编译一次。[记录](../experiments/vvp_review/results.json)保存本次 vvp、iverilog、Yosys、五个 VPI 插件与各项输入的 SHA-256。原档没有失败时的 vvp 二进制或插件摘要、当时的 `sim`、原始诊断、调用栈和实际并发度。Icarus 生成的 `sim` 含本地插件路径及本次编译产生的标识，不能假定跨编译逐字节相同。

| 文件 | 本次 SHA-256 前缀 | 与归档比较 |
| --- | --- | --- |
| input.sv | `a5bce442378d` | 两份成功档案一致 |
| netlist.v | `e11bddedabec` | 两份成功档案一致 |
| compact.v | `08cdc6649714` | 两份成功档案一致 |
| tb.v | `49eba60c5319` | 两份成功档案一致 |
| trace.hex | `59ea125674c9` | 两份成功档案一致 |
| sim | `530cad7e5901` | 本轮固定 |
| vvp 12.0 | `e0a087a4906d` | 本轮固定，历史仅可比较版本串 |

## 受控复测

[独立观测程序](../experiments/vvp_review/observe.py)每约 100 毫秒读取本次启动的 vvp 进程自身的 `/proc/<pid>/limits` 和 `status`。用可执行文件身份验证进程。每次在独立目录启动，先后校验输入，收齐 `PASS 10746` 且无诊断才算通过。仅显式指定试验的命令调整自己的软限额。旧调用方式复原 `3c85b29` 内层的 `vvp sim`、工作目录内的输入文件名、stdout 管道与 stderr 合流。外层仍保留进程监护、空标准输入和 900 秒上限。

| 调用方式 | 实测软限额 | 采样次数 | 观测到的最大 VmStk | 结果 |
| --- | ---: | ---: | ---: | --- |
| 双日志 | 8 MiB | 1,539 | 136 KiB | 10,746 拍通过 |
| 双日志 | 128 MiB | 1,553 | 136 KiB | 10,746 拍通过 |
| 旧合流管道 | 8 MiB | 1,337 | 136 KiB | 10,746 拍通过 |
| 增强记录 | 8 MiB | 1,205 | 136 KiB | 10,746 拍通过 |

第四组另有独立监护进程的 1,206 次采样，最大映射同为 136 KiB，子进程峰值驻留内存 74,628 KiB。监护器记录的五个插件在运行前后均可读且摘要一致。

`VmStk` 是栈的映射大小。它不能给出逐条指令的栈消耗，采样也可能遗漏短暂事件。各次运行有时间重叠，耗时只作复测记录，不比较快慢。没有以更小的栈、错误输入或人为终止模拟历史故障。

## 后续故障如何处理

[N4a 和 N4b 共用的 vvp 调用](../experiments/n4a/hardware/bench.py)已接入增强留存。工具不自动提栈或重试。若再收到信号，该路径停止，在 `target/n4-process/attempt-…/` 保留如下证据。

- `inputs/` 保存当次 `sim`、对应 RTL 或分组网表、`tb.v` 和 `trace.hex`。先锁定实际编译程序，避免重编后覆盖现场。
- `request.json` 保存命令、必需输出、输入指纹、可执行文件指纹及 [VVP 文件头](../xdl_tools/process/vvp.py)显式给出的绝对路径 VPI 插件摘要。缺失或变更按失败处理。仅按模块名在运行时搜索的插件未纳入文件校验。不会自动复制或分发外部插件。
- `observation.json` 和 `result.json` 区分信号、超时、中断、诊断、缺文件和功能失配。记录继承的栈限额、工具的实测栈限额、栈映射最大采样、子进程峰值驻留内存、退出状态和两路原始日志。很短的命令可能没有栈样本，空缺保持未知。
- 对可信的本地失败目录用 `python3 -m xdl_tools.process "$record"` 单独复查。先核对输入、工具与插件文件，另建目录，不改旧记录。栈限额沿用复测环境，须比对两份报告的实测值。若同输入再次收到信号，保留现场并由工具维护者在相同构建下检查中断时的调用栈。成功重跑不能消除初次失败。

## 复测命令

Linux 与 procfs、GNU time、Icarus 12.0、Yosys 0.52 及[第 18 阶段对应的 release 构建](../experiments/stage18/README.md)均须就绪。冻结时核对指定编译器摘要。以下命令从仓库根运行，`w` 使用尚不存在的独立目录。两种软限额都需在已有硬限额范围内。

```sh
export XDL_COMPILER="$PWD/target/next/root/release/xdl"
w=target/vvp-check
python3 -m experiments.vvp_review.freeze --compiler "$XDL_COMPILER" --out "$w/frozen"
python3 -m experiments.vvp_review.observe --frozen "$w/frozen" --stack-mib 8 --out "$w/run8"
python3 -m experiments.vvp_review.observe --frozen "$w/frozen" --stack-mib 128 --out "$w/run128"
python3 -m experiments.vvp_review.observe --frozen "$w/frozen" --stack-mib 8 --legacy-pipe --out "$w/pipe8"
python3 -m experiments.vvp_review.observe --frozen "$w/frozen" --stack-mib 8 --out "$w/capture8"
python3 -m experiments.vvp_review.report --from-runs "$w" --out "$w/report.json"
python3 -m experiments.vvp_review.report
python3 -m unittest discover -s experiments/vvp_review -t .
python3 -m unittest discover -s experiments/process_review -t .
```

首次两组对照在增强留存功能落地前运行，原始记录仅包含运行所需的 `sim` 和 `trace.hex` 摘要。四份记录均基于同一次冻结。最后一组额外查验五个插件、输入四文件及监护进程的资源采样。以上命令使用更新后的留存机制。

主要提交为冻结与归档核对 `0e53be04b95f`、资源与插件留存 `d66d86055f43`、栈和管道对照 `9c8b4ccb3695`。

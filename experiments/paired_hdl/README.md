# 四语言独立修改台架

用同一组端口、激励、行为和状态要求比较四种单文件改稿。每份稿都用实际编译器生成 SystemVerilog，分别用同一测试台回放 RTL 和综合后的网表。计时从打开题目开始，包含公开检查和独立核验。工具等待、交稿时间与最终通过时间分开统计。方法见[配对协议](../../docs/roadmap.md#如何判断-ai-修改更有效)。

## 先用公开例子验证环境

在仓库根运行。宿主需 Linux x86-64、Python 3.10+、bubblewrap、JDK 21、Icarus 12、Yosys 0.52。按[Chisel](../stage94/chisel/README.md)、[SpinalHDL](../stage94/spinal/README.md)、[Veryl](../stage94/veryl/README.md)准备离线工具，缓存根默认 `target/stage94`，可用 `--cache DIR` 指定。使用 Chisel 7.17.0、Scala 2.13.18 和 firtool 1.162.0，SpinalHDL 1.15.1 和 Scala 2.13.12，Veryl 0.23.0。Xumi 程序由主持人指定。Icarus 的配套程序目录为安装根下的 `lib/x86_64-linux-gnu/ivl`，Yosys 数据目录为 `share/yosys`。

```sh
x=target/release/xumi
python3 -B -m experiments.paired_hdl.smoke "$x"
```

这会从[已发表的采样历史](../hdl_history/README.md)生成四档检测输入，演练一次四路并发交卷。越区后修正、公开漏检、首稿错后修正和首稿正确各走一条路径，收卷后重跑全部六份稿件。演练不计入独立作答。

## 交给出题人

每题一个目录 `SUITE/方向/题名/`，方向和题名用小写英文字母开头，可含小写字母、数字、下划线。

- `task.md`：四语共用的修改要求、允许的行为差异、结构目标和参数范围。不要把区别配置的输入或答案写进题面。
- `start/`、`solution/`、`mutant/`：每个目录各四个完整源码文件，见下表。顶层统一为 `Trial`，扁平端口同名、同方向、同宽。参数表顺序固定，支持布尔值和 0 到 2³¹−1 的整数，无参数时用 `{}`。
- `case.json`：按下例列出全部检查。首项只能是 `public.sv`，另有至少两份 `hidden_*.sv`。每份是独立的 `module tb`，例化默认值的 `Trial dut(...)`，自行驱动和比对所有受影响的引脚。遇错用 `$fatal(1, ...)` 报首差；正确结束只打印一次独占行的 `$display("PASS");`，然后 `$finish;`。不要依赖测试台外的文件、命令或网络。
- 三份源码须在规定区域之外逐字节相同。各可改区域前后各占一行 `// BEGIN name`、`// END name`，名字用小写标识符，不能嵌套或重名。标记本身不可改。单份稿件至多 64 KiB。

| 文件 | 约定 |
| --- | --- |
| `Trial.xum` | 原生 `-P NAME=VALUE --emit sv` |
| `chisel.scala` | 无包名、无启动器，`class Trial(...) extends RawModule`；无参写 `Trial()` |
| `spinal.scala` | 无包名、无启动器，`class Trial(...) extends Component`；同样按 JSON 顺序传构造参数 |
| `Trial.veryl` | `$prop::NAME` 读取 Veryl.toml 属性，关闭项目名前缀和外部库 |

例如下面是[采样历史](smoke.py)的部分配置。四组参数均按 `W, EXTRA, TAG_MSB` 顺序送入构造器：

```json
{
  "kind": "fix",
  "cases": [
    {"tb":"public.sv", "params":{"W":8,"EXTRA":0,"TAG_MSB":true}, "state":[9,9]},
    {"tb":"hidden_mix.sv", "params":{"W":13,"EXTRA":2,"TAG_MSB":false}, "state":[42,42]},
    {"tb":"hidden_wide.sv", "params":{"W":65,"EXTRA":1,"TAG_MSB":true}, "state":[132,132]},
    {"tb":"hidden_edge.sv", "params":{"W":1,"EXTRA":0,"TAG_MSB":false}, "state":[2,2]}
  ]
}
```

`state` 是 Yosys `synth -flatten -noabc` 后单比特触发器数量闭区间。每项另可设 `comb_max`（组合单元上限）和 `depth_max`（组合逻辑级数上限）。仅验可展平为普通组合逻辑和触发器的电路。门数和逻辑级数不代表物理时序。

```sh
python3 -B -m experiments.paired_hdl check "$x" "$suite/$direction/$task"
```

检查原稿、正解与错稿的每一档。所有源码都必须可编译、可综合、通过端口比对。功能扩展 `add` 和修复 `fix` 的原稿要在公开输入中实际出错；等价重构 `refactor` 的原稿要通过全部行为检查，但超出公开硬件预算。正解全部通过。错稿至少有一组隐藏输入能同时在 RTL 和网表中观察到行为错误。封存的 `preflight.json` 会保留每一份错稿具体在哪些配置中漏检。接收者另核对题意和激励是否独立。

## 主持与派题

主持人先固定 Xumi 修订及构建、具体工具链、任务、判据、可用文档、模型设置和预算。单独记录本次比较所用各版本和 Xumi 源码提交，按[仓库指南](../../AGENTS.md)在 docs/ 留存 Markdown 报告。下面命令中的 `suite` 是题库根目录，`p` 和 `answers` 必须尚不存在。使用绝对路径，不要移动运行中的目录。

```sh
p="$(mktemp -d)/packets"
answers="$(mktemp -d)/answers"
python3 -B -m experiments.paired_hdl create "$x" "$suite" "$p" -j 4
python3 -B -m experiments.paired_hdl serve "$p" -j 8 &
judge=$!
```

`create` 复制实际程序、三份源码和测试台，复验全部题目后才产生派题清单。每轮用固定种子 172 打乱题序，再轮换语言顺序。每方向至少三题、至少三个方向，每题每语三次，九题时共 108 份。服务显示 `ready 108` 后依次分发 `001` 到 `108`。同题同轮的四种语言占相邻四号。每个编号交给一个不继承上下文的会话，**每个会话只拿自己的编号目录**。可并发作答。服务端的 `-j` 分别限制公开和独立核验的并发数。

建议统一向作答者提供下面的说明，替换实际目录名：

> 进入指定目录，运行 `python3 -B trial.py open`。根据题面只修改 draft/ 中指定文件的标记区。需要补读只用 `python3 -B trial.py more source` 或 `python3 -B trial.py more public.sv`。不许读取其他目录、脚本、答案、外部文档或技能，不得另行运行编译或检查。每稿运行 `python3 -B trial.py submit`，只按返回的公开结果修正。公开通过、收卷或超时立即停笔。回报编号、稿数和公开结果。

每位作答者 15 分钟。公开检查最多三稿，公开通过即封卷。每稿先保存完整源码，再做区域、公开配置和硬件检查。隐藏评分独立排队，只读这一稿的字节快照，不向会话返回。每个编译过程只挂载工具、运行库和临时工作目录，隔离网络；测试台在后端另行加载。不同编号的目录约束由主持人和会话遵守，使用同一宿主账号时不作为操作系统访问控制。

## 收卷和复算

所有会话交卷或到期后再关闭服务，等待独立检查全部退出。未作答的编号以空事件表保留。

```sh
python3 -B -m experiments.paired_hdl finish "$p"
wait "$judge"
python3 -B -m experiments.paired_hdl collect "$p" "$answers"
python3 -B -m experiments.paired_hdl replay "$x" "$suite" "$answers" -j 4
```

`collect` 输出逐稿源码、每次操作与工具记录 `attempts.jsonl`、题目预验 `preflight.json`、逐会话 `samples.csv` 和汇总 `summary.json`。交付用时按打开题目到首次通过公开和独立检查的时刻，排队、检查和交稿时刻分别保留；失败、超时留在分母。配对耗时只取双方都成功的题目和轮次。见[统计口径](report.md)。

`replay` 从封存的稿件、原始题库和指定程序重跑公开与隐藏检查，核对修改范围、编译、引脚、资源及行为判定，不改原始时间。重放不增加独立会话。

# 工程师为什么希望把约束写在 HDL 旁边

2026-12-23。下面是有原帖、代码或最小复现的个案。提问者描述使用成本，维护者说明工具行为，两者都值得保留。个别反馈不能代表普遍发生率，历史讨论也不能用来推断最新版仍有同样问题。

## 两个合理但相反的诉求

**“我不想把同一条约束在每个工程重新写一次。”** 在 [Altera 社区 315400](https://community.altera.com/discussions/quartus-prime/set-false-path-in-vhdl/315400)，AhmadZaklouta 为跨项目复用的库尝试把两句 SDC 拼进 VHDL 属性，反复遇到转义问题。回复者建议单独放 SDC，提问者解释这样又要每个工程单独维护。[另一例](https://community.altera.com/discussions/quartus-prime/sdc-directives-in-hdl/326088)展示了属性内嵌 SDC 并匹配层次名的办法。就近书写解决了携带问题，字符串里的名字和 Tcl 仍需另一套检查。

**“我不想每次复用都记得在 GUI 里手动挂约束。”** [多实例同步器讨论](https://www.reddit.com/r/FPGA/comments/1rj9it3/how_do_i_write_a_constraint_targeting_a_ff_in_all/)中，提问者要定位每个实例首级触发器的 D 引脚，担心复制设计时忘记关联局部 XDC，后来用属性定位。另有 [Simon Richter 的分频器问题](https://electronics.stackexchange.com/questions/401099/sdc-constraints-for-reusable-component)，同一组件用于多个域，期望派生钟的分频比直接取各实例参数。两个场景都需要**每实例重新绑定**，模块上写一次不能变成全工程宽泛匹配。

现成的三种做法可以组合。

| 现有方案 | 借到 Xumi 的做法 | 仍需避免的成本 |
| --- | --- | --- |
| [Quartus 实体级 SDC](https://docs.altera.com/r/docs/683243/25.3/quartus-prime-pro-edition-user-guide-timing-analyzer/using-entity-bound-sdc-files)和[加载次序](https://docs.altera.com/r/docs/683243/25.3/quartus-prime-pro-edition-user-guide-timing-analyzer/sdc-file-precedence) | 模块内用相对对象，支持随组件附带独立文件。列出处理顺序、作用实例和实际效果 | 嵌入 HDL、RTL 约束与网表约束可能在不同阶段生效。要检查目标工具最后采用了哪条 |
| [tsfpga 模块组织](https://tsfpga.com/module_structure.html#scoped-constraints)自动收集局部约束，并以同名实体和源文件配对 | 将约束声明为库依赖，实例化即纳入构建 | Xumi 可用显式模块符号连接到文件，移动文件或重命名时给出断开的依赖 |
| [Taxi 异步 FIFO 的 Vivado 脚本](https://github.com/fpganinja/taxi/blob/master/src/axis/syn/vivado/taxi_axis_async_fifo.tcl#L9-L32)逐实例查读写时钟、限制指针延迟和偏斜 | 每个方向用自身的时钟、协议、实际端点生成检查清单 | Tcl 中的寄存器名依赖具体 RTL。公共接口应保留指针和同步级的逻辑角色，映射后逐位回查 |

## 内联注释值得保留什么

对 [Blink](../../examples/blink/next.xum) 试了两条伪指令。原型[词法器](../../experiments/syntax/parser.py#L28-L37)跳过 `//` 到行末。下列复查在仓库根运行，三种输入得到相同的 108 个词元文本（含结束标记，未比较位置）。

```sh
python3 - <<'PY'
from pathlib import Path
from experiments.syntax.parser import tokenize
src = Path("examples/blink/next.xum").read_text()
a = src.replace("    const HALF", "    //% clock clk period 20ns\n    const HALF")
b = a.replace("20ns", "10ns")
streams = [[t.text for t in tokenize(s)] for s in (src, a, b)]
print([len(s) for s in streams], streams[0] == streams[1] == streams[2])
PY
```

若新工具将其中一行解释为有效约束，旧编译器仍能顺利编译出一份没有相应检查的设计。类似的移植问题也出现在综合指令中。[Yosys 词法器](https://github.com/YosysHQ/yosys/blob/main/frontends/verilog/verilog_lexer.l#L522-L534)识别特定 `translate_off` 注释并警告移植性。[Verilator 历史讨论](https://github.com/verilator/verilator/issues/24)里维护者反对这种指令，用户却有数十份自动生成的厂商文件，无法手改。这是注释承载语义的类比，指令本身与时序无关。

**设计结论。** 保留同文件、紧邻声明的体验。以下是调研时比较的选项。最终[采纳正式属性、模块声明和独立文件](../timing.md#三种入口怎样选择)，普通注释不承载约束。

| 写法 | 适合什么 | 用来决定取舍的编辑 |
| --- | --- | --- |
| `//% clock clk period 20ns` | 仅作历史方案对照 | 删除注释、改错前缀、格式化断行时容易丢语义。若作为专用语法，需要保留词元、版本检查和定位，成本接近正式声明 |
| `in clk: clock @period(20ns)` | 固定周期紧邻时钟端口 | 对象随端口改名，括号区分正式属性和已有的裸域名 |
| `timing clock clk = hz(CLK_HZ)` | 顶层局部约束。普通注释解释依据 | 改参数自动重算，改错引用在前端报错。作为正式声明，旧语法应明确拒绝 |
| 外置 `timing for Blink { … }` | 板卡、模式、复杂接口和随包交付的局部规则 | 切换板卡无需改模块。删除依赖文件必须失败，防止退回无约束构建 |

## 更值得自动化的四件事

| 真实反馈 | 建议给人和 AI 的共同反馈 |
| --- | --- |
| [OpenSTA #562](https://github.com/parallaxsw/OpenSTA/issues/562) 和 [OpenTitan #32195](https://github.com/lowRISC/opentitan/issues/32195) 是同一报告者移植约束时发现的一个案例。所测修订省略 `set_sense` 的可选类型会令停止时钟传播的要求失效，路径仍显示满足。 | 记录要求的传播边界与实际到达沿。既查应该存在的路径，也查应该停止的时钟。不能仅以命令成功作为证据 |
| [Yosys #1807](https://github.com/YosysHQ/yosys/issues/1807) 中用户对比同一个 LUT2 的三种例化。把 INIT 写成属性，历史版本的 ISE 报错，Vivado 告警忽略。 | 功能参数和工具属性分别检查，展示 INIT 生效值及来源，四组输入逐个核对 |
| [Yosys #5641](https://github.com/YosysHQ/yosys/discussions/5641) 中 zapta 分不清哪些器件文件适合检查、哪些可跑仿真。维护者指出 `cells_sim` 也可能含黑盒声明。[cocotb #4362](https://github.com/cocotb/cocotb/discussions/4362) 中已有 VCS 流程能跑，换到 cocotb 1.9.2 的构建入口后用户用数日排查预编译的 Xilinx 库。 | 为每个实例打印本次任务所用模型、库名、搜索路径与编译顺序。可导出清单接入已有工程，并区分声明可见、模型已加载和行为已验收 |
| [Yosys #6163](https://github.com/YosysHQ/yosys/issues/6163) 用户在 Tang Nano 9K 报告读后停使能并清零时，RTL 与禁用块 RAM 的结果和另一版实板结果不同。该报告不足以确定硅或映射故障。 | 保留映射前后首个失配事件、使能、复位、旁路值、目标单元与工具版本。没有对应行为模型时列为未验证，避免凭最终输出猜根因 |

将以上问题做成编辑任务时，分别记录初次正确率、漏掉的约束与模型、从诊断到正确修复用时、人工能否由报告回到源行。引入假路径、删除断言或降低检查范围取得的正裕量不能算修复。

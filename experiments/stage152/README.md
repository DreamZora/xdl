# 双钟存储与异步队列：有界反例

## 先固定验收条件

基线 `1930cb20`，程序 `3f2e46a8`。使用现有单域 SAT 路径比较 [cell.xum](cell.xum) 和 [overwrite.xum](overwrite.xum)，在生成 SAT 问题前就因双时钟和 RAM 被拒绝。原 SAT 路径的时钟约定不变；本组为显式有限日历单列。

[八事件日历](cell.json)按输入的笛卡尔积展开。第 1 行只建立历史。第 2 行同时复位，读寄存器已知为零而 RAM 尚未写。第 4 行铺满整字，第 6 行只改低位，读时钟在这两个写沿均停住。第 7 行下降沿检查高位仍来自第 4 行，第 8 行检查低位来自第 6 行。两次数据各任取 0、1、2、3，合计 16 条路径，独立答案为 `(first & 2) | (second & 1)`。全字覆盖错误应有 8 条反例，最早在第 7 行。错误修复后重放同一条见证应仅报采样通过，再完整复查才能有界通过。

变体：未铺满整字就只写低位，低位已知但高位未知；只核低位可通过，要求高位不能报通过。读写同刻同址若写掩码全零则没有写入；若变为仅最高位有效，必须报碰撞。不可达输入假设、未触发、超时、输入错误均须与通过分开。异步队列使用另一个独立的日历和交付模型。

## 在仓库根复测

设 `x` 为本次构建的程序。先检查日历内的断言，再对照故障实现。两个返回非零的例子分别为第 7 个事件的反例和原样复现，退出码都是 1。

```sh
x=target/release/xumi
d=experiments/stage152
work=$(mktemp -d)
"$x" verify "$d/cell.xum" --calendar "$d/cell.json"
"$x" verify "$d/cell.xum" --equiv "$d/overwrite.xum" --calendar "$d/cell.json" >"$work/report.json"
"$x" verify replay "$d/cell.xum" --equiv "$d/overwrite.xum" --report "$work/report.json"
"$x" verify replay "$d/cell.xum" --equiv "$d/cell.xum" --report "$work/report.json"
```

[异步队列](queue/README.md)还比较同值和异值的两次交付。完整隔离复测用 `python3 -m experiments.stage152 "$x"`，静态版加 `--static-orc`。宿主需要 Linux、Python 3.10+、bubblewrap 和 ldd，隔离区只有对应程序、必要运行库和文件输入。即使使用静态 ORC 程序，有限穷举也使用事件解释器。检查器逐项核对输入假设、未定义位、计数、首差和修复，另验同址零掩码、碰撞、超时、未触发、不可达和参数冲突。

## 用测试台反例和生成的存储结构联验

包含第 146、149 和 152 阶段的同一个原生程序可运行：

```sh
python3 -m experiments.stage152.combined "$x"
```

[联验](combined.py)把 `bench --shrink` 缩减的四拍先展开为低电平、再上升沿，共八个事件。在 A 的受理沿改变负载和时延，检查回执前先完成的是哪一项。B 的负载固定为 34，反馈票号仍为 34。另按同一份合同生成并行和分银行两种表，用[两个分银行地址](interleave.json)比较授权及最终读取，最后故意令两个低高字节掩码不重叠的请求寻址到同一行，核对授权差别。

不运行宿主脚本时，可直接给两份生成的表使用 `xumi verify parallel/capture.xum --equiv banked/capture.xum --calendar experiments/stage152/interleave.json`。两份 `memory generate` 输入均取 `experiments/stage149/device/capture.toml`，把 `depth` 改为 2，分别追加 `policy = "parallel"`、`policy = "banked"`。在全部六个事件中，非复位写入沿是第 4 个事件。只把第 3 个事件的 `wa` 改为 `[2, 0]` 会在写入前出现授权反例。

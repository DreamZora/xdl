# 第 163 阶段独立验收：事件标志合并

[预登记](../through165/README.md) `becf9812`。两文件电路在上升沿更新事件集合。同步高复位清空，`update=0` 时保持，否则先移除 `keep` 中为零的旧标志，再加入 `raised` 中的新标志。监视口 `monitor` 直接显示 `spare`，此输入不得用于更新。以[集合模型](oracle.py)判读每个沿前、沿后观测，不用原设计生成预期。

## 冻结时的输入与判据

[默认计划](plan.json)列出八种可编译变体，每次从原始源码开始替换。其中 `commute` 只交换两个可交换运算的操作数，和原版都是正确对照。[公开五拍](short.jsonl)的两路输入始终相等，保留掩码不是全零就是全一；[独立五拍](separate.jsonl)分离来源并注入部分保留和同拍冲突。每个首差均应在沿后，输出为 `flags`。

| 改动 | 公开行为 | 仅凭接线或预算 | 独立行为 |
| --- | --- | --- | --- |
| `hold` 停止更新时仍采样 | 第 4 拍，3→0 | 不拒绝 | 通过 |
| `reset` 复位为 1 | 第 1 拍，0→1 | 不拒绝 | 第 1 拍，0→1 |
| `reroute` 换成监视口输入 | 通过 | 违反 `pending.bank.incoming` 来源 | 第 2 拍，7→2 |
| `duplicate` 复制一组寄存器 | 通过 | 展开状态 6 位，限 3 位 | 通过 |
| `priority` 新标志也被清除 | 通过 | 不拒绝 | 第 4 拍，2→0 |
| `whole_word` 错用整字保留 | 通过 | 不拒绝 | 第 3 拍，2→7 |
| `bit_four` 五位配置漏掉最高位 | 通过 | 不拒绝 | W=3 下通过；[W=5](wide.json) 第 3 拍，17→1 |

只看 W=3 时，公开行为应抓住 2 项，加接线和预算后抓住 4 项，独立输入只能揭示其余 2 项漏检，不能算公开检出。`bit_four` 在三位配置中没有区别，不能据此保证所有参数。没有独立故障证据时，无反例也不能算检出。

## 单独核对行为和逻辑状态

基线为第 156 阶段普通和静态程序 `4a0af7b5`。从本目录执行，`x` 为原生程序绝对路径：

```sh
"$x" pending.xdl --lib flag_bank.xdl --sim short.jsonl
"$x" pending.xdl --lib flag_bank.xdl --sim separate.jsonl
"$x" pending.xdl --lib flag_bank.xdl -P W=5 --sim wide.jsonl
"$x" wiring check wiring.json pending.xdl --lib flag_bank.xdl
```

宿主从仓库根可用 Python 3.10+、Yosys 0.52、Icarus 12 与 vvp 验证上述逐项判据。`jit` 指向静态 ORC 程序。只查解释器时省略两个选项。

```sh
python3 -B -m experiments.stage163hold.baseline "$x" --jit "$jit" --synth
```

[基线复查](baseline.py)在临时目录处理所有源码替换。对原版、可交换对照、重复状态和只错在五位的变体，三位配置在复位后遍历 8 个原状态和全部 2,048 组输入，每步前先装入原状态，共 32,769 拍，解释与 ORC 均匹配。另对原版、可交换对照及重复状态在两档核对双 RTL、字级和门级 RTLIL 综合前后输出。三位配置为 3 个触发器、6 个组合单元；五位配置为 5 个触发器、10 个组合单元，均 2 级。重复状态被综合器合并，但仍超出展开声明预算。

## 用冻结后的变异分析检查盲区

先在本目录执行。第一轮的独立输入揭示漏检，退出 1；复放应退出 0，显示六个有证据的变体。第三条命令将五位配置的高位事件作为正式检查，应检出 `bit_four`，退出 0。

```sh
out=$(mktemp -d)
set -- mutants pending.xdl --lib flag_bank.xdl --plan
"$x" "$@" plan.json > "$out/report.json" || test "$?" = 1
"$x" "$@" plan.json --replay "$out/report.json"
"$x" "$@" wide.json -P W=5
```

[独立验收](../../docs/stage-163-hold.md)还逐项比较缩减后的输入与集合预期，另用真实变体复放、修改探针后恢复。宿主从仓库根运行，需 Python 3.10+、Linux 和 bubblewrap。省略 `--yosys` 跳过额外六步有界求解。只读隔离工程中不挂载 Python 或仓库。

```sh
python3 -B -m experiments.stage163hold "$x" --yosys "$(command -v yosys)"
```

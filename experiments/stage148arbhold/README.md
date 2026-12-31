# 分投货品，再收齐各工位的封箱单

每笔货物来自一个申请者，目的地为对应工位。选中后遇到背压不能因新申请改选。各工位的收据必须同拍齐备且出口许可时才一起消耗。同步复位期间调用方须同时撤下 `online`；复位后重新从低编号申请者开始。接受按上升沿前 `accepted` 位计。

## 公开改线例

[改线题](TASK.md)将入口 i 的货品交给第 (i+1) mod N 个工位，仍向 i 确认接收。收据沿相反方向重排。第 3 个事件，2 号来源首先送往 0 号工位，因此 `offered` 应为 1 而非 4。以下[组件首稿](answers/library/1/packing.xdl)应通过 75 个事件；把文件换成[起点](library/packing.xum)应在第 3 个事件报错：

```sh
d=experiments/stage148arbhold
x=target/release/xumi
"$x" "$d/answers/library/1/packing.xdl" --library-root experiments/stage148arb/lib --events "$d/public.jsonl"
```

## 三、五路复测

从仓库根执行。宿主需要 Python 3.10+、Icarus Verilog、vvp、Yosys；引擎只读取工程和向量。加 `--jit` 要求传入支持 LLVM ORC 的程序，`--simulation-only` 跳过外部硬件工具。静态程序加 `--static-orc` 代替 `--jit`，另需 Linux 与 bubblewrap，检验隔离运行、漏库拒绝及修复复用。

```sh
python3 -B -m experiments.stage148arbhold "$x"
# 收录后，显式用新的标准根复测同一批输入
python3 -B -m experiments.stage148arbhold "$x" --std stdlib
```

运行时仅改临时副本的导入名和故障注入点。输出 8 行 JSON，分别为原题与改线、两个参数和两种实现。查[原判据](plan.md)、[独立模型](oracle.py)、[各档硬件成本及交付](results.jsonl)，以及[验收报告](../../docs/stage-148-arb-hold.md)。收据必须组合汇合，因此[早收反例](receipt_probe.xum)应在[第三事件](probe.jsonl)报告 `consumed` 实际为 4。寄存汇合的合适用途另见[独立预登记](buffered/PLAN.md)。

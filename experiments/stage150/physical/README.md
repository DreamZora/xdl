# 端到端检查实际生成的适配器

公开判据基线 `18f0c1b2`。传输 8 位数据，时钟上升沿前 `valid & ready` 才算一次交付，沿后检查新状态。用十进制 165 连续占两个槽，另有 0、255 和仅最高位不同的数据。不能以最终读值或一条位宽声明代表交付正确。

- [单钟合同](../local.json)要求能容纳三项，最早交付可在接受后第 1～3 沿。比较 `fifo` 和 `pipeline` 的实际产物。用接受时刻加 1 或 3 作为队首最早可见时刻，不读取内部级。两版在阻塞下都须恰好吃满三项；满时允许同拍弹出和换入。同步复位时清空整队，不计握手。除输出时刻外核对逐项顺序，复位撤销的项另计。
- [双钟合同](../cross.json)要求四项，源和目的分别上升沿，共同异步高复位，各端同步释放。跨域测试用独立累计传输数和两沿观察历史。只推进源时不得过早开放；两端同时沿不能读取同沿写入。满时停钟复位，先停源再停目的，切换时钟速比直到排空。以连续时钟下第一笔的交付间隔作比较，不用它推断停钟期间的等待上限。
- 两类都固定原始输入和独立预期。翻转一次实际接受的高位，检查第一次可见错误和修复后的完整仿真。Verilog、SystemVerilog 分别解析，连同两级 RTLIL 逐一核对综合前后同一批引脚值。用 `xumi diff` 对比同一单钟合同的两种选择，分开看逐拍、事务和 `synth -flatten -noabc` 后资源。结果不属于具体器件的布局布线或时序结论。

## 先比较一笔数据

从仓库根执行。下列命令只需同一份 `xumi` 和标准库。第 2 拍送入 165，比较[五拍输入](one.jsonl)中的旧版沿后预期和两版的实际交付。看 JSON 的 `behavior.first_difference` 和 `behavior.transactions[0]`，前者应在第 2 拍沿后，后者应为 `matching`、`first_shift=[3,5]`。

```sh
x=target/debug/xumi
d=experiments/stage150
out=$(mktemp -d)
for choice in fifo pipeline; do
  "$x" wiring emit "$d/local.json" "$choice" --library-root stdlib >"$out/$choice.xum"
done
"$x" diff "$out/fifo.xum" "$out/pipeline.xum" --library-root stdlib \
  --sim "$d/physical/one.jsonl" --transaction 'dst_valid&dst_ready:dst_data' --json
```

## 复测三份实际生成的模块

```sh
python3 -m experiments.stage150.physical "$x" --library-root stdlib
```

可追加 `--jit /path/to/kit/xumi`，以显式 ORC 对照同一组输入。宿主需要 Linux、Python 3.10+ 标准库、Icarus Verilog 与 vvp 12.0、Yosys 0.52。脚本在临时目录中按合同重新规划，逐一选择、生成、复查、注错及恢复。逐拍激励先按[独立模型](oracle.py)算好；硬件回放和 `xumi diff --synth all` 分别测量通用综合结果。见[验收报告](../../../docs/stage-150-physical.md)。

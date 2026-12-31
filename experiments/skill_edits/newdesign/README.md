# 从端口定义实现逐帧峰值报告

按[题面](create/task.md)只替换 [burst_peak.xum](project/burst_peak.xum) 的空实现。作答包使用 `experiments.stage165.packets.prepare`，任务名为 `create`。只公开题面、接口、接线、预算和 11 拍样例，不发放参考解或独立测试。

在仓库根用已构建的原生程序检查参考解：

```sh
x=target/release/xumi
d=experiments/skill_edits/newdesign
"$x" "$d/project/burst_peak.xum" --sim "$d/create/public.jsonl"  # 预期第 2 拍沿前 ready 首差
"$x" "$d/create/solution/burst_peak.xum" --sim "$d/create/public.jsonl"
"$x" wiring check "$d/create/wiring.json" "$d/create/solution/burst_peak.xum"
```

独立验收用 Python 3.10+ 标准库编排，电路只需原生程序。传入的工作目录包含候选 `burst_peak.xum`。追加 `orc=True` 需要带 LLVM 的程序，`hardware=True` 需要 Yosys、Icarus Verilog 和 vvp。

```sh
python3 - "$x" "$d/create/solution" <<'PY'
from pathlib import Path
import sys
from experiments.skill_edits.newdesign.oracle import score
print(score(Path(sys.argv[1]).resolve(), "create", Path(sys.argv[2])))
PY
```

以完整帧中的首个最大样本为准。默认 W/T=12/5，另测 1/1、5/13 和 65/7，每组 401 拍。核对首拍复位后的全部输出、此后每拍沿前与沿后值、端口类型、时钟复位与寄存器预算。对照反例：若多样本帧的末样本不能替换旧峰值，公开检查仍通过，独立测试在默认参数第 7 拍沿后应读到 2048，错误实现读到 2047。

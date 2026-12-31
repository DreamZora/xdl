# 第 130 阶段：电芯校准与调音台

用原生程序检查[电芯校准卡](calibration/array/calibration.xum)的三种操作：

```sh
xumi=target/release/xumi
d=experiments/stage130hold
"$xumi" "$d/calibration/array/calibration.xum" --sim "$d/short.jsonl"
```

第一组写入 `(1,1)`，读出 `alarm=1, trim=6`；第二组同时清除该项，两字段都为零；第三组越界，保持原值 `alarm=0, trim=14`。替换为[显式版](calibration/plain/calibration.xum)可核对相同引脚。

## 完整复测

从仓库根执行，开发机使用 Python 3.11+、Linux x86-64、bubblewrap、Yosys、Icarus Verilog 和 vvp。去掉 `--verify` 输出本次 JSON。

```sh
python3 -B -m experiments.stage130hold "$xumi" --verify
```

- [逐位预期与故障](oracle.py)独立于 Xumi。解释时用[无时钟沿的探针](calibration/probe.xum)引入未知控制；四种硬件输出在测试台直接驱动 X。[接线版](calibration/wiring.xum)单独检查静态操作。
- 冷、热注错与恢复用 `--session-v1`。隔离环境只挂入程序、Linux 运行库、单份 Xumi 和测试向量；160 组二态输入直接附带引脚预期。
- 调音台的两个新会话先后收到同一[任务](edit/TASK.md)、[起始模块](edit/console.xum)、[语法提示](edit/common.md)，另各读[显式](edit/plain.md)或[数组](edit/array.md)写法。每份限 15 分钟，只允许改模块体；不自行编译、查看其他材料或求助。首稿通过公开的 `--emit ir` 即收卷，编译失败才反馈诊断，最多两次修订。隐藏预期不用于调试。

[任务摘要](../through136/README.md)于 `8f665307` 登记。开发基线 `d45a5c3b`。2026-12-29 16:53:00 UTC 实现 `e145066f` 冻结；独立会话按事先给出的合同出题，未读取实现。详细任务、故障与预期于 16:53:34 UTC 封存，此后才运行候选。封存前在基线上发现起始模块误用了多参数 `cat`，两臂统一改成嵌套的二参数调用。题目与判据在 `12359b27` 公开，重跑只计为回归。见[逐项结果](results.json)及[验收报告](../../docs/stage-130-hold.md)。

# 共享标定表和独立双屏调色板

用一个数组预言两路独立读数，检查保持、同址旧值、掩码写和复位。见[结果与采用范围](../../docs/stage-119-hold.md)。

## 重放

从仓库根运行。使用基线 `90e451d3` 的默认 release、冻结于 `51604fff` 的[试用库](../stage119/lib/)、Python 3.11+、Yosys 0.52、Icarus 12.0 和 nextpnr-ice40 0.9-3。若 iCE40 模型和器件表不在 `/usr/share`，设置 `XUMI_ICE_ROOT` 为含 `share` 的工具根并提供 bubblewrap。

```sh
python3 -m experiments.stage119hold target/engineering/base > target/hold-119.json
diff -u experiments/stage119hold/results.json target/hold-119.json
```

[脚本](__main__.py)检查解释器逐位已知状态及硬件 IR 中每个实例的数组和读寄存器。Verilog 和 SystemVerilog 先独立解析，字级与门级 RTLIL 经 Yosys 转为仿真视图。四格式分别在 `synth -flatten -noabc` 前后用 Icarus 回放。两题默认参数还用生成的 SV 做 HX8K 映射、原始器件模型回放和布局布线。通用路径要求首个复位沿之前的读寄存器为未知；器件模型 `cells_sim.v` 用 `SB_DFF_INIT` 将这些触发器置零，因此该路径首个沿前检查零。自首个复位沿起，所有路径共用相同预期。

## 独立任务

[登记](../engineering/README.md) `9985029e`。2026-12-29 15:36:43 UTC 在独立目录完成[标定表原版](calibration/direct.xum)、[修改任务](edit/task.md)、起始模块和[隐藏判据](oracle.py)的封存及自检。候选 15:36:59 UTC 提交，接到冻结通知后才查看接口、编写[迁移版](calibration/library.xum)和库调用说明。故障按预定的四种行为在迁移版临时副本中注入。先按正确预期查首差，再独立计算该错义的全程结果，对照解释器及四种输出。

配对修改先发库题，再发显式题。两个独立会话在各自目录仅能读[任务](edit/task.md)、[共同语法](edit/notes.md)、[起始模块](edit/palette.xum)及所属写法的说明（[库](edit/library.md)或[显式](edit/direct.md)），用 shell 只改 `palette.xum`。同一默认模型设置，限 900 秒，默认参数编译失败时返还首条公开诊断，至多再交两稿；编过即收卷，不用隐藏反馈改稿。[记录](answers/times.json)为系统纳秒时间戳：发题前、提交文件的修改时间、公开编译结束和独立验收结束。首个诊断原文附在相应记录内，无诊断的记录省略该字段。精确模型修订和 token 无法观测。

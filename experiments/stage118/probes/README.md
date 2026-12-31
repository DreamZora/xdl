# 不改端口，分开看两路内部读数

[面板](panel.xum)只输出两位告警，内部有两个相同的[采样槽](holder.xum)。槽在使能时更新四位读数，最高位置位才报警。[第 3 拍](stimulus.jsonl#L3)后两路告警都是 0，但两个槽分别保留 4 和 5。手动把内部寄存器接到顶层再调试，可能改变综合结果和外部接口。可以直接按逻辑路径观察：

```sh
d=experiments/stage118/probes
python3 -m xumi_tools properties "$d/panel.xum" --lib "$d/holder.xum" \
  --sim "$d/stimulus.jsonl" --probe panel.buf.always --probe panel.peer.always \
  --probe panel.buf.large
```

从仓库根运行。默认编译器为 `target/release/xumi`，其他路径加 `--compiler FILE`。需要 Python 3.11+、`iverilog` 和 `vvp`。沿用[验证工具](../../../docs/stage-109.md)的单上升沿、同步高复位、已知二态、无存储宏边界。探针仅适用于 `--sim`，不参与形式证明。

- 以模块名开头，后接实例名和信号名。坐标可写 `position_log.readers.item[1]`。工具用 `netmap` 的实际 Verilog 名逐层定位，保留转义结尾；`buf`、`always`、`large` 都是 Verilog 关键字，调用者无需加反斜杠。
- `probes.signals` 按路径给出定义、声明文件、行列、角色和位宽。`probes.samples` 记录每拍的 `before` 与 `after`，首个复位沿前未采样，整组为 `null`。有符号值以非负位型传递。第 4 拍首槽从 4 变为 12，`large` 从 0 变为 1；第 6 拍沿前保持 12，沿后因复位变为 0。
- `engine: iverilog` 表示内部值来自对已核验 Verilog 的层次引用。工具在临时目录构建独立测试台，并逐个采样点核对驱动的引脚、时钟及解释器公开输出。未知值、路径错误、重复路径和外部输出不一致都拒绝交付观测值。

从仓库根运行 `python3 -m unittest experiments.stage118.test_probe` 复测。测试覆盖两个共享定义的实例、13 个沿前后采样点、坐标与错误路径，注入第 4 拍沿前或沿后告警错误，要求指出相位。额外核对探测前后 Verilog、SystemVerilog、字级和门级 RTLIL 均逐字节不变。

# 复测原生等价、反例与计分

[使用方法](../../docs/stage-134-equivalence.md)包含只用 `xumi` 重放的反例。
[三份计分表](trials/README.md)从原始输入和独立预期开始，不需要外部求解器。

在仓库根执行。开发机需要 Rust、Python 3.10+、Linux x86-64、可创建用户命名空间的
Bubblewrap、`ldd` 和 Yosys 0.52。Python 仅在宿主准备测试输入、核对结果和历史参考。
隔离内只挂载候选程序、显式工程输入及运行库；形式检查再加入 Yosys 和它需要的运行库、
`/proc` 与 `/dev`，无 Python、仓库、网络或全局包缓存。

```sh
cargo build --release --locked
cargo test --locked --bin xumi --test verify_sat --test verify_trials
python3 -m experiments.stage134equiv target/release/xumi --yosys "$(command -v yosys)"
python3 -m experiments.stage134equiv.trials.compare target/release/xumi
```

[隔离验收器](__main__.py)沿用[第 25 阶段的故障和独立判据](../stage25/protocol.md)。
每个入口分别比较外部 `Reference`、`Monitor` 和两份 Xumi。两版 Xumi 的正例交换加法或
逻辑或的操作数，或重排名实绑定；负例只改表中的一处。每项检查都分别读取 SV、Verilog、
字级 RTLIL 和通用门网表。每个格式单独验预测、断言和前提，不比较求解器选出的任意具体数字。

| 设计与输入 | 注错 | 形式首差 |
| --- | --- | --- |
| [八位加法器](../../examples/adder/next.xum) | 忽略输入进位 | 第 1 组 |
| [单槽](../../examples/elastic/next.xum) | [阻塞时改写](overwrite/Elastic.xum) | 第 4 拍沿前 |
| [告警面板](../../examples/imports/AlarmPanel.xum)的相对路径及逻辑库键入口 | 电源组误接热告警确认 | 第 4 拍沿前 |

四入口、四格式、两种参考、正反例共 64 项。预期 `proved=8`、`bounded=24`、
`counterexample=32`。从各份报告取出 32 条等价反例、16 条断言反例和 32 条触发见证，
分别对照整数、队列、置位集合模型和监测条件。32 条等价反例再用不含 Yosys 的
`verify replay` 对照故障与修复，预期 `recovered=32`。

另查缺工具、缺绑定、端口改宽、时钟当数据、未定义常量、真超时、浅窗口、恒假触发和
只错监测器。未知状态分别通过已触发却缺少历史的计分输入及不明确的 SAT 日志解析单测覆盖；
实际硬件求解都返回了确定结论。定种子计分另按[历史复核说明](trials/README.md#开发复核)
核对三工程共 15,360 组样本。

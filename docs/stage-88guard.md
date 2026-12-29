# 88f　核验器的仿真选项与生成行保护

**[88e 的两项限制](stage-88e.md#采纳前的限制)均已复现并在隔离程序中修复。** 直接核验网表时，Rust 库会拒绝仿真模式。若写出器和紧凑格式之间的行结构发生变化，比较端返回指向源码的 `E_TARGET`。32 次定向故障均受控拒绝，撤掉故障后全部恢复。原 CLI 的消息和优先级保持一致。

[预登记](../experiments/stage88guard/README.md#预登记) `0cc50975` 固定 A 为 88e 的静态版 `d5e210eb`。B 为相同配置的 `ef73b519`，仅叠加[补丁](../experiments/stage88guard/guard.patch) `294e4981`。此次复用 A 的原程序与源码，核对摘要。RC2 和核心默认实现没有变化。

## 从库调用时也要拒绝互斥选项

[库级测试](../experiments/stage88guard/guard_api.rs)直接构造三位异或电路，用当前映射调用 `SavedMap::verify(&build, comments, true)`。A 返回 `Ok(())`，预期拒绝的测试在首次调用就失败。原 CLI 有自己的检查，因此单跑 CLI 看不到这处缺口。

B 在库入口检查直接网表与仿真选项的组合，错误带顶层文件名和声明区间。开关源注释两种设置下，当前映射和改过顶层名的映射都优先报告 `E_TARGET`。不开仿真选项时，正常直接映射通过，注释设置不符时报过期，再次核对原件通过。普通双 RTL 映射保留仿真模式，按真实生成模式核对，选错模式时报过期。两条路径另与原来的 `Build::verify_netmap`、`Build::verify_rtl_map` 借用接口核对。

CLI 仍先完成严格解码。带 `--sim-rtl` 的残缺对象先报 `E_STALE_MAP: invalid JSON: EOF`，可解析的直接映射仍只报 `--sim-rtl does not apply to netmap`。这两个反例分别归档为 `parse_first` 和 `mode_first`。

## 生成端与读取端的结构不一致

88e 把一行追踪记录压缩为六个 JSON 值。读取外部错误行时会保留不等标记。若写出器将来改变字段、比较端却仍要求旧结构，则旧程序在处理自己生成的行时触发 `expect`。这是内部格式演进风险，外部错误行本身没有触发这项断言。

B 让行比较返回可恢复错误，保留该定义中首个失败行的文件、区间、目标、表名和键。即使后续同名行更新检查结果，首错也保留到定义结束。生成端缺表同样拒绝，比较两张表时还核对当前表的结构。内部故障不再复用外部不等标记，因而双方都缺字段时也不能通过。

[定向注入](../experiments/stage88guard/guard_injected.rs)只进入额外 Rust 测试副本，逐项改变字级或门级、单元或导线、四种结构和两种外部输入。生成端分别增加字段、删除源区间列号、替换为 null 或数组。外部使用合格映射，或把相应表的行全部换成 null。每次都在同一份已编译工程上撤掉故障，再核对原件。

| 测试副本 | 捕获原断言 | 返回 E_TARGET | 恢复通过 |
| --- | ---: | ---: | ---: |
| A，88e | 32 | 0 | 32 |
| B，88f | 0 | 32 | 32 |

[原始测试日志](../experiments/stage88guard/results/rust.json.gz)保留 A 的两项失败。测试用 `catch_unwind` 逐次捕获 A 的断言以便继续下一个输入。正式核验代码直接返回错误。B 通过四项专项测试和包含这四项在内的 492 项默认 Rust 测试，另有 10 项默认忽略。格式及 Clippy 通过。

## 静态程序复测

- [工程归档](../experiments/stage88guard/results/controls.json.gz)重新生成 R6c、N4b 和 R8 的实际文件，逐一比对 88e 的来源、输出、命令与完整错误消息。三工程每份程序 18 次合法核验通过、39 次错误按原优先级拒绝。另验严格解析、错件和带镜像 RAM。
- [附加归档](../experiments/stage88guard/results/extra.json.gz)复跑 91 个行变体，7 个通过、84 个拒绝。另用[独立实体与映射组合](stage-88equive.md)的 167 项输入，在有效、修改、恢复三个时点和两份程序上核对 1,002 次回复。退出值、标准输出、错误文字及其先后顺序与原记录相同。

本组只验这两处保护及原 CLI 兼容性。没有对 B 新做正式计时、独立峰值或硬件回放。不得把原程序的性能或其他配置的实跑结果归给本次静态程序。

## 从仓库根复核

```sh
python3 -m experiments.stage88guard.review
python3 -m unittest discover -s experiments/stage88guard -t .
```

重建、故障副本、原失败和完整工程的命令见[复测入口](../experiments/stage88guard/README.md#从仓库根复测)。

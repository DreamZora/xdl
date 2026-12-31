# 复测测量链和工单转接

用支持 `connect` 的默认 release。从仓库根执行，需 Python 3.11+、Yosys、Icarus 和 vvp。

```sh
cargo build --release --locked --bin xumi
python3 -B -m experiments.stage116hold target/release/xumi >target/hold116.json
cmp experiments/stage116hold/results.json target/hold116.json
```

[预登记](../engineering/README.md)在 `9985029e`。详细[判据](contract.md)与[独立预期](oracle.py)于 15:37:11 UTC 在隔离目录只读封存，基线 `90e451d3` 的三档显式版均通过。接到候选修订 `ebddfc5a` 后才实现成组版和发出两道同题修改；`d89bc676` 公开材料。

- [测量流水](meter/group.xum)在两级弹性槽中按先入先出交付。与[逐字段写法](meter/plain.xum)对照，不读设计内部状态来构造预期。六项注错及双重交换对照仅使用解释器和常驻编辑，记录首次诊断、源位置和撤销恢复。
- [工单切换](edit/task.md)只提供题面、[原顶层](edit/router.xum)、[已有子模块](edit/code_swap.xum)及各自的[成组](edit/group.md)或[逐字段](edit/plain.md)说明。两个隔离会话、相同默认模型，限时 15 分钟，只有公开编译失败时允许再改两次。仅可提交 `router.xum`。时间从各自发题前到最终写入，包含两臂处理只读模板权限的等待。提交前未披露隐藏判据。
- 两版测量流水和两份答案分别用常驻 V1 冷、热请求核对完整引脚、接口方向、计划复用及实例。四种硬件各在综合前后用相同的独立输入和预期检查。详见[观察结果与边界](../../docs/stage-116-hold.md)及[原始记录](results.json)。

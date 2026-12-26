# 双 RTL 映射验收输入

按[路线图](../../docs/roadmap.md#映射前置验收)固定观察对象。只检查命名逻辑对象和可观测连接。输出位置从实际生成文件核对，不能依赖行尾注释。

| 输入与源位置 | 应检查的交付 |
| --- | --- |
| [TraceTop](../../examples/mapping/TraceTop.xdl#L7-L12) | `left` 和 `right` 共用 `TraceLane$STEP$1`，两条完整路径有各自的 `count[7:0]`。输入 `data_a/b` 对应左右 `data`。输出 `a/b` 分别由 `left.value/right.value` 驱动，对应父级 `left$value/right$value`。副本走 `twin` |
| [TraceLane](../../examples/mapping/TraceLane.xdl#L6-L12) | 名为 `count` 的寄存器在复位后从 0 开始，每拍模 256 加 STEP。两个加法 `add_a`、`add_b` 各自连接到输出，同一实例内可合并，不得混用左右状态。`unused` 的异或无消费者，可删除。在两种原始 RTL 中三者均应存在 |
| [顶层](../../examples/mapping/board.xdlt)与[右路](../../examples/mapping/right.xdlt) | 默认场景只有一个 10 ns 主钟。两路 `clk` 均接顶层，只有右路带外置子约束。只改 `data_a` 的最大输入预算要拒绝旧映射，RTL 和硬件保持不变 |
| [Core32](../../examples/rv32/Core32.xdl#L2-L29) | 核实 `clk`、`req_valid`、`addr[31:0]`、`pc[31:0]`、`phase[2:0]`、`ip[31:0]`、`instruction[31:0]` 的声明、位与角色。`dec.insn` 和 `imm.insn` 均读 `instruction`，`regs` 接同一根时钟 |

## 基线复测

从仓库根执行，双 RTL 分别检查。时序报告须列出 `TraceTop.left` 和 `TraceTop.right`，共用定义只有一份。

```sh
cargo build --release --locked
set -- examples/mapping/TraceTop.xdl --lib examples/mapping/TraceLane.xdl \
    --timing examples/mapping/board.xdlt --timing examples/mapping/right.xdlt
target/release/xdl "$@" --emit timing
target/release/xdl "$@" --emit sv
target/release/xdl "$@" --emit v --no-source-comments
target/release/xdl "$@" -P RIGHT_STEP=2 --emit ir
```

## 首错与恢复

- 移动源注释后，行列应跟随，名字与去掉注释的电路不变。`RIGHT_STEP=2` 仅右路换特化。按每次编辑、撤销、重做的顺序逐步比较常驻与干净构建。
- 交换 `a` 和 `b` 的驱动，保持 `copy_a/b` 不变。用两路不同数据，首个可区分拍应在 `a` 读到右路结果。追到 `TraceTop.right.value`，预期为 `TraceTop.left.value`。只看语法或位宽无法判错。
- 用旧映射配修改后的源码、约束或 RTL 文件，再恢复。输入错配必须拒绝。独立保存优化前后对象和实际位连接，只有可证明的删减才记为删除。缺少对应证据要标未跟踪，删除与未跟踪均不计入存活对象覆盖。

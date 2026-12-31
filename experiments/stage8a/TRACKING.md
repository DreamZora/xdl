# 8a　直出对象的来源、合并与删除

复用[双 RTL 映射夹具](../rtl_map/README.md)。从同一个 Xumi 工程分别调用 Rust 的 `--emit rtlil`、`--emit gates` 和 `--emit netmap`。Yosys 直接 `read_rtlil`，不经 Verilog 读入。输出文件、映射、源码与时序约束必须来自同一份构建。

## 检查方法

- [TraceTop](../../examples/mapping/TraceTop.xum) 有两个共用定义的实例。`left.data` 和 `right.data` 分别读取顶层的 `data_a` 和 `data_b`。检查所有实例引脚及父级返回线的逐位对应。把 `a` 与 `b` 的来源对调，结构检查须指出 `TraceTop.left.value` 未接到 `a`，行为检查须在第 2 拍沿前发现 `a` 预期 255、实际 37。
- [TraceLane](../../examples/mapping/TraceLane.xum) 的 `count[7:0]` 在两个实例各有一份状态。字级查八位同步复位单元，门级查八个独立状态单元。以 `read_rtlil`、`opt_merge`、`opt_clean -purge` 后的三个快照见证位连接。位编号只在单个模块的单个快照里有效。
- `add_a` 和 `add_b` 同时连接到独立输出。字级加法器经过合并后两个端口仍须接到同一个驱动。门级逐位检查端口和驱动，枚举全部 65,536 对八位 `count` 与 `data` 验证输出。分开报告直出时的共享和后续合并。
- 字级 `unused = count ^ data` 没有消费者。要证明删除，须分别找到清理前的无负载驱动和清理后消失的单元。门级该 XOR 可能与加法器的传播位重合。即使 `unused` 名字消失，实际仍参与求和的门也不能记为删除。另在临时副本把 `unused` 改成按位或，单独核对八个无负载门被删除。缺少任一关键证据即失败。
- 关掉源码注释后重新检查。另改源行、右路参数、返回接线和板级约束，再切回原工程。每次比较新进程与常驻结果，过期映射或过期网表文件须拒绝。另在多文件 [Core32](../../examples/rv32/Core32.xum) 上检查引脚与寄存器。

## 从仓库根复测

需要 Python 3.10+、Yosys、Icarus 与 vvp。运行下列命令，临时变异和读回文件都在独立目录内。

```sh
cargo build --release --locked
python3 -m unittest experiments.stage8a.test_tracking
python3 -m experiments.stage8a.tracking --compiler target/release/xumi --json target/stage8a-tracking.json
```

结果仅适用于这些工程与指定优化过程。合并和删除按各自证据报告，不能把改名或未知来源算成已确认删除，也不能据此推断器件布局布线后的覆盖率。

# 具名载荷的原生特化

保留叶模块的选择和更新策略，将调用方的类型传给 [capture](capture.xdl)，再转给 [choose](choose.xdl)。叶模块不读具体字段，不以位宽代替类型。显式版 [explicit](explicit/) 使用同一套端口和寄存器时序，按三种载荷分别编写。

```sh
d=experiments/stage115
target/release/xdl "$d/sample_log.xdl" --lib "$d/capture.xdl" --lib "$d/choose.xdl" --emit ir
target/release/xdl "$d/command_bank.xdl" --lib "$d/capture.xdl" --lib "$d/choose.xdl" --emit sv
```

- [记录测量值](sample_log.xdl)：两份带报警的测量值同时到达。健康者优先，健康状态相同则按配置选择。同步上升沿采样，暂停保持，复位优先。对 3 位、4 位补码值穷举两端数据、报警和偏好，留意最小负数；修改嵌套类型时查布局是否跨层正确失效。
- [控制寄存器组](command_bank.xdl)：两条操作码路径和一条目的地路径独立使能。两位操作码有保留码，端点编号恰好也是两位。交换控制只影响下一次写入。独立枚举两份操作、两份目的地、所有使能位和交换位。检查状态是否串用，故意注入同宽异型和同型异源两种错误。
- 每个 `capture` 是一个无旁路的整字保持槽，状态等于载荷宽度；使能时覆盖，无应答队列。同步高复位将全部数据置零，对枚举即第 0 项。最终端口给出实际位型。预期由[逐项模型](vectors.py)给出。

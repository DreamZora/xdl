# 原生属性复测

[命令说明](../../docs/stage-134-properties.md)中的仿真、双钟检查、探针和反例重放只需 `xumi` 与输入。下例复跑 [第 118 阶段](../stage118/README.md)的派工输入，不需要预处理。

```sh
x=target/debug/xumi
d=experiments/stage118
"$x" properties "$d/cases/dispatch.xum" --sim "$d/tickets.jsonl" \
  --ordered issue_id retire_id --accept accepted --deliver retired \
  --within 3 --cancel clear --probe dispatch.count
```

## 开发机隔离验收

从仓库根执行。第一条测试不依赖外部工具。完整隔离复测用 Linux x86-64、bubblewrap、ldd、宿主 Python 3.10+、Yosys 0.52、Icarus 12 和 vvp，按 Debian 多架构目录定位 Icarus 的 ivl 文件。Python 只在宿主机组织输入与独立判据。隔离进程断网、清空环境，只挂载编译程序、原始数据、输出目录、运行库及本次操作显式选择的外部工具，含 Icarus 所用的系统 shell。

```sh
cargo test --locked --test native_properties --test native_contracts
cargo build --locked --bin xumi
python3 -m experiments.stage134properties.isolated "$x" \
  --yosys "$(command -v yosys)" --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)"
```

带 LLVM ORC 的构建用 `cargo build --locked --bin xumi --features llvm-orc`，再在最后一条命令加 `--orc`。显式事件只运行解释器。保留工程与独立编辑使用[单独的判据](hold/README.md)。

## c2be309f 的实测结果

- [独立输入生成器](../stage118/cases/oracle.py)给出 4,105 拍光电读数与 1,452 拍派工。解释器和 ORC 的历史、稳定、顺序、覆盖及四个首差与[原始记录](../stage118/cases/results.json)一致。错拍、乱序、停顿变值均在第 4 拍发现。第 6 拍漏交 9 时，普通响应仍报告两个请求都得到满足。两设计的四种硬件输出检查前后逐字节相同。
- [异步 FIFO](../../examples/storage/async_fifo.xum)48 个事件，含同时沿、停钟、复位和重启。交付期限 2 个目的域有效沿时，第 22 行应有 10 却未交付；保存前缀可原样复现，重复写入同一文件被拒。期限 4 时共接受 4 笔、交付 3 笔、复位取消 1 笔。
- [两实例面板](../stage118/probes/README.md)7 拍，解释器、ORC 和 Icarus 的寄存器及组合探针相同。未提供外部程序时显式请求被拒，提供后恢复。
- 四种输出的两拍读数关系均为 `proved`；派工稳定性只在 8 拍内通过。错误延迟、停顿变值及错误同拍断言共 12 份 Yosys 反例均由解释器复现。前两类的 8 份 JSONL 另在不挂载求解器时重放；正确设计在同一前缀没有违例。前缀可能还有未决项，不能视作已排空。

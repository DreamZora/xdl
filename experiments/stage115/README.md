# 具名载荷的原生特化

保留叶模块的选择和更新策略，将调用方的类型传给 [capture](capture.xum)，再转给 [choose](choose.xum)。叶模块不读具体字段，不以位宽代替类型。显式版 [explicit](explicit/) 使用同一套端口和寄存器时序，按三种载荷分别编写。

```sh
d=experiments/stage115
target/release/xumi "$d/sample_log.xum" --lib "$d/capture.xum" --lib "$d/choose.xum" --emit ir
target/release/xumi "$d/command_bank.xum" --lib "$d/capture.xum" --lib "$d/choose.xum" --emit sv
```

- [记录测量值](sample_log.xum)：两份带报警的测量值同时到达。健康者优先，健康状态相同则按配置选择。同步上升沿采样，暂停保持，复位优先。对 3 位、4 位补码值穷举两端数据、报警和偏好，留意最小负数；修改嵌套类型时查布局是否跨层正确失效。
- [控制寄存器组](command_bank.xum)：两条操作码路径和一条目的地路径独立使能。两位操作码有保留码，端点编号恰好也是两位。交换控制只影响下一次写入。独立枚举两份操作、两份目的地、所有使能位和交换位。检查状态是否串用，故意注入同宽异型和同型异源两种错误。
- 每个 `capture` 是一个无旁路的整字保持槽，状态等于载荷宽度；使能时覆盖，无应答队列。同步高复位将全部数据置零，对枚举即第 0 项。最终端口给出实际位型。预期由[逐项模型](vectors.py)给出。

## 运行公开对照

在仓库根先构建默认的 `target/release/xumi`。复测需要 Python 3.11+、Icarus、vvp 和 Yosys。激励写入临时工作目录，硬件检查调用[四格式回放](../stage107/__main__.py)。如需比较旧工具读取显式源码的结果，在第一条命令后、重定向前加 `--baseline 旧程序路径`。

```sh
python3 -m experiments.stage115 target/release/xumi > target/payload.json
cmp experiments/stage115/results.json target/payload.json
```

每个版本先由解释器复核状态，再分别导出 SystemVerilog、Verilog、字级 RTLIL、门级 RTLIL，逐格式核对综合前后引脚值、端口顺序、触发器和组合代价。常驻快照检查同宽不同类型、同类型错误来源、枚举改名以及有符号读数改宽、误改无符号，每次与新进程及撤销结果对照。已知输入与同步复位之后的采样不包含初始未知位。

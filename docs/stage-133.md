# 用外部 RTL 替换一个实例

`xumi rtl_ip` 现在按完整路径替换一个叶实例。[两路谷值监测器](../experiments/stage133/hold/gauges.xum)左右共用同一套 Xumi 定义；把右路换成 [SystemVerilog IP](../experiments/stage133/hold/sensor.sv) 时，左路仍用 Xumi 实现。工具按展开后的叶参数核对引脚，用同一批输入比较 Xumi、接入后的 RTL 和综合结果。

从仓库根运行。以下命令使用 Linux、已构建的 `xumi` 和受信任的本地 RTL。显式提供 Yosys（含 ABC 与技术映射文件）；回放另需 Icarus 和 vvp。用户操作无需 Python。

## 先看实际接口

```sh
x=target/release/xumi
ys=$(command -v yosys)
iv=$(command -v iverilog)
vv=$(command -v vvp)
d=experiments/stage133/hold
"$x" rtl_ip --rtl "$d/sensor.sv" --module sensor -P TOP_BIT=4 --yosys "$ys"
```

`inspected` 表示 Yosys 展开了这一组外部参数。`ports.X` 和 `ports.Q` 应当都是 5 位补码，方向分别为输入和输出。多个文件逐个给 `--rtl`。没有 Xumi 时，`-P` 直接指定外部参数；未指定的使用外部默认值。

## 只替换右路

```sh
work=$(mktemp -d)
set -- "$d/gauges.xum" --lib "$d/probe.xum" --lib "$d/valley.xum" -P W=3 \
  --instance gauges.right.monitor --manifest "$d/ip.toml" --yosys "$ys"

"$x" rtl_ip "$@" --write-lock "$work/ip.lock"
"$x" rtl_ip "$@" --lock "$work/ip.lock" --sim experiments/stage133/short.jsonl \
  --iverilog "$iv" --vvp "$vv" --out "$work/bound.v"
"$iv" -g2012 -s gauges -tnull "$work/bound.v" "$d/sensor.sv"
```

第一条返回 `checked`，检查签名及集成综合，不给行为结论。第二条应返回 `sampled`、`samples: 8`、`parameters: {"TOP_BIT": 4}`。把 `bound.v` 和原始 IP 一起交给下游；`--out` 仅在两种硬件视图都通过后创建新文件。

- **参数与引脚。** [清单](../experiments/stage133/hold/ip.toml)的 `rtl` 相对清单目录解析。`[pins]` 从逻辑端口映射到外部引脚，未列出者按同名匹配，要求一一对应。`[parameters]` 列出全部外部参数，每个表达式只能引用叶实例实际参数、十进制整数、括号及 `+ - * /`；除法须整除，中间值和结果在 0…2³¹−1 内。省略该表时按同名同值传递。例中顶层 `W=3` 经中间层成为 `BITS=5`，只需在清单写一次 `TOP_BIT = "BITS - 1"`。
- **路径。** 省略 `--instance` 时选顶层，仍要求叶模块。若外部模块与顶层同名，以报告中的 `top` 为准。[发射器](../src/rtl/cells.rs)保留未选路径可达的定义，只为选中路径上共享的模块另建副本，不给其他实例添加状态或延迟。显式库输入可用 `--lib`、`--library KEY=FILE` 或 `--library-root`。
- **定位。** `physical_symbols` 列出这条路径的实际模块名。`binding_line` 指向交付文件中的 `physical` 实例。`connections` 记录逻辑端口、原调用点、外部引脚和声明，`declaration` 的文件名通过 `rtl[].local` 对应到 `rtl[].file`。`bound_connections` 是替换后父模块调用点的实际行列；不要把逻辑 RTL 的坐标套到交付文件上。
- **依赖锁。** `--write-lock` 只新建锁；`--lock` 在启动外部工具前核对同一份锁。锁包含清单及 RTL 内容摘要、有序文件列表、实例路径、参数与 Xumi 源码闭包。输入改动后先复核，用新的输出路径重建锁。激励可更换。仅接收自包含的可信 RTL；不要依赖额外头文件、运行时文件或包脚本。

## 没有 Xumi 模型时怎样对照

```sh
"$x" rtl_ip --manifest experiments/stage133/blink.toml -P CLK_HZ=12 \
  --cosim examples/blink/cycle.jsonl --yosys "$ys" --iverilog "$iv" --vvp "$vv"
```

这个[外部接口](../experiments/stage133/blink.toml)显式给出时钟、复位及可选的完整物理端口表。若指定 `[ports]`，方向、位宽、符号必须与特化后的实际接口一致，`signed` 默认假。独立[七拍预期](../examples/blink/cycle.jsonl)直接检查原始 RTL 与综合网表，成功返回 `external_sampled`、`simulation: external_only`、`model: false`。此时 `--sim` 报 `E_MODEL`。有 Xumi 模型才使用 `--sim`；解释器会先检查向量中给出的独立预期，再将自己的全部输出与两种硬件视图比较。

回放范围为组合或单上升沿、同步高复位的二态电路。输入和预期都使用非负位型；端口须为零基降序的标量或位向量，具名复合载荷先显式打包。时钟隐含，首拍必须复位。`--cosim` 每行要写完整 `inputs` 和 `expect`，时序电路从第二拍起另写 `before`。通过只覆盖所给激励和可见端口。

- 退出 1：硬件首差在 `first`，含从 1 开始的拍号、相位、信号、预期、实得、输入及 `rtl` 或 `synth` 视图。
- 退出 2：检查或工具失败，例如 `E_LOCK`、`E_PARAM`、`E_PORT`、`E_SCOPE`。Xumi 自身违反独立预期时，`error` 保留 `E_MISMATCH` 和首差事件。
- 退出 4：外部进程超时，每次调用限 60 秒。

## 验收与迁移

[旧入口](stage-120.md)的 `--compiler` 改为直接运行所选 `xumi`。现在必须显式传外部工具路径，同一特化的多个实例也可以单独选择。[隔离复测](../experiments/stage133/README.md)覆盖同名顶层、外部协仿、两个公开工程及共享定义；[保留题](../experiments/stage133/hold/README.md)在实际交付文件上把外部输出钳零，证实只有目标路径改变。5 位配置替换前后均为 10 位触发器，组合单元由 57 增至 59；这是通用综合计数，不是物理时序结论。

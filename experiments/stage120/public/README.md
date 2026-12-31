# 用外部 RTL 替换 Xumi 叶实例

[packet_meter](packet_meter.xum) 负责接收条件，[byte_counter](byte_counter.xum) 负责累计字节数。接入 [Verilog 计数器](legacy_bytes.v) 时保留原父模块，只替换 `packet_meter.u`。从仓库根运行，需 Python 3.10+、已构建的 `xumi`、Yosys 和 Icarus（含 `vvp`）：

```sh
x=target/release/xumi
d=experiments/stage120/public
work=$(mktemp -d)
python3 -m xumi_tools rtl_ip --rtl "$d/legacy_bytes.v" --module legacy_bytes -P N=4
python3 -m experiments.stage120.public.vectors packet_meter 3 > "$work/packets.jsonl"
python3 -m xumi_tools rtl_ip "$d/packet_meter.xum" --lib "$d/byte_counter.xum" \
  --instance packet_meter.u -P W=3 --compiler "$x" \
  --rtl "$d/legacy_bytes.v" --module legacy_bytes \
  --sim "$work/packets.jsonl" --out "$work/bound.v"
iverilog -g2001 -s packet_meter -tnull "$work/bound.v" "$d/legacy_bytes.v"

# 两个工程的四档参数、注错、恢复及综合对照
python3 -m experiments.stage120.public "$x"
```

单独提取 IP 接口时指定外部参数 `N`；联调只设顶层 `W`。实例传递 `N=W+1`，将 `W` 改为 9 时同步把向量生成命令中的 3 改成 9，外部代码及端口映射无须修改。每次导出要用新路径。`bound.v` 调用原 IP，编译时一起传入两个文件。

## 独立预期与首错

[向量生成器](vectors.py) 不读取硬件输出。计数器在上升沿同步高复位，优先于传输。`ready=!pause`；非复位且 `valid && ready` 时累加净荷，`framed=1` 时还要计入包头。预期先用无限精度整数累计，观察时再取低 N 位。首拍复位只查沿后，之后每拍查沿前和沿后，覆盖暂停、无效输入、回绕和暂停中复位。

[脉冲滤波器](impulse_filter.xum) 整体替换为 [SystemVerilog 中值滤波器](legacy_median.sv)。三个补码样本按有符号整数排序，取中位数并标记中心点是否被替换。引脚传非负位型。1、3 位穷举，9、65 位用最小值、−1、0、1、最大值的笛卡尔积。

`W=3` 时，[复测程序](__main__.py) 注入 12 项故障，失败均不产生绑定文件，恢复原路径的正确源码后重新通过。

- 改参数名报 `E_PARAM`，改方向、位宽或符号报 `E_PORT`。同宽的净荷和包头若在 Xumi 父模块接反，两种实现都会用错输入；独立预期在第 2 拍沿后检出 `E_MISMATCH`（期望 1，实得 7）。
- 外部实现内部互换长度，也在第 2 拍沿后得到 7；多插一拍则得到 0。忽略使能在第 3 拍沿后得到 15 而非 1。仅在 `SYNTHESIS` 分支去掉使能，首差来自综合网表。
- 将复位提前到输出组合逻辑，第 8 拍沿前读到 0 而非 2；暂停时屏蔽复位，同拍沿后仍读到 2 而非 0。滤波器内部误做无符号比较，第 34 组得到位型 4 而非 5。

## 两种实现的硬件代价

工具 `ae356c3e` 配合 `target/engineering/base`、Icarus 12.0、Yosys 0.52，解释器、绑定 RTL 与综合网表各通过 770 组滤波输入和 448 拍计数输入。下表在导出的 Verilog 上另跑 `synth -flatten -noabc`，排除 `$scopeinfo` 后统计通用单元，包含触发器。每份绑定先确认恰好一个外部实例。滤波器无状态，计数器两种实现均为 W+1 位状态。

| W | 滤波器组数 | 滤波器：Xumi / 外部 | 计数器拍数 | 计数器：Xumi / 外部 |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 8 | 18 / 33 | 40 | 11 / 11 |
| 3 | 512 | 62 / 81 | 136 | 33 / 33 |
| 9 | 125 | 202 / 225 | 136 | 117 / 117 |
| 65 | 125 | 1540 / 1569 | 136 | 948 / 948 |

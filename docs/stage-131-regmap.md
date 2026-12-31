# 第 131 阶段：用 xumi 直接生成寄存器电路和软件接口

将原有命令中的 `python3 -m xumi_tools regmap` 换成 `xumi regmap`。同一个可执行文件从 [TOML 表](../experiments/stage123/panel.toml)生成电路、主机接口、地址表和自检激励，再执行仿真：

```sh
set -eu
d=$(mktemp -d)
xumi=target/release/xumi
"$xumi" regmap experiments/stage123/panel.toml --out "$d"
"$xumi" "$d/panel.xum" --sim "$d/panel.jsonl"
"$xumi" "$d/panel.xum" --emit sv -o "$d/panel.sv"
```

仿真末行应有 `"checked":20`。C/C++ 用户包含 `panel.h`，Rust 用户加载 `panel.rs`，核对偏移、有效位和硬件输入时查 `panel.md`。这些文件与 `panel.xum` 和 `panel.jsonl` 同批生成。改表后用新目录，随工程一起切换五个文件。目标目录只能不存在或为空，不能是软链接。失败返回 1，诊断以 `E_REGMAP` 开头。例如把 `version` 偏移改为 8 会报 `register[2].offset: 0x8 overlaps register[1]`。索引从零开始，修正第二项后可原地重试。

## 哪些访问有副作用

[表的格式与引脚时序](stage-123.md#什么时候会改写)沿用原约定。每行独占一个 4 字节对齐的地址，宽度默认为 32，取值 1 到 32。同步高复位优先。非复位上升沿仅在 `req & ready` 时完成访问，等待时调用者应保持命令不变。连续两个完成沿是两笔事务。

- `rw` 按 `wstrb` 选择字节，`ro` 读取实时输入，不存状态。
- `rc` 用 `take_名称` 读取沿前值并清零，不能用来无副作用轮询。写 `ro` 或 `rc` 都会报错。
- `w1c` 用 `clear_名称` 一次写入待清位，不能先读后改。同沿的硬件置位优先于软件清零；即使总线等待或拒绝访问也记录新事件。

[原生生成器](../src/commands/regmap/)保留寄存器名和软件接口。旧工具允许把寄存器命名为 `old`、`new` 或 `now`，但会生成与 RAM 保留字冲突的内部线名，编译报 `E_NAME`。原生入口只将这些读路径的内部线名改用 `value_` 前缀。[回归](../tests/regmap_cli.rs)在同一张只读表中检查这三种名字和 `reset`、`old_data`，22 拍全部通过。

## 迁移验收

[隔离复测](../experiments/stage131regmap/README.md)只给 `xumi` 原始表、空输出区和系统运行库。地址重叠、最后一个文件写入失败均未发布部分结果，修复后成功。非空目录拒绝覆盖。宿主机再用[旧入口](../xumi_tools/regmap/)独立生成对照。面板原版、改版、采集器和仪表四张表共 20 个文件逐字节一致，附带激励分别通过 20、20、20、24 拍。

| 独立检查 | 本次结果 |
| --- | --- |
| [面板主机访问](../experiments/stage123/host/) | 将增益寄存器从偏移 0、12 位移到偏移 16、9 位。C11、C++17、Rust 2021 各自实际访问，读回由 `0x7a5` 变为 `0x1a5`。旧软件访问新表报错，复位值 `0x123` 保持 |
| [采集器](../experiments/stage123/__main__.py) | 179 拍独立字节和事件预期，覆盖最高偏移 `0xffff_fffc`、16 种字节使能、等待与同沿置位。四种输出综合前后均通过，各 50 位触发器、420 个组合单元、12 级 |
| [APB 和 AXI4-Lite](../experiments/stage123/bus/) | 178、464 拍，四种输出综合前后均通过。各 73 个等待拍、8 个错误响应。强制全字节写时分别在第 16、33 拍误清 `q_pending`，撤销后通过 |
| [独立仪表](../experiments/stage123/hold/) | 解释器核对 470 拍，含 191 个等待沿、7 次等待取消和 118 笔拒绝。交换采样、忽略等待和清错寄存器分别在第 2、4、6 拍首次失配，恢复后通过。另验三种软件客户端与 Markdown 地址和复位值 |

四种输出为 Verilog、SystemVerilog、字级和门级 RTLIL。硬件成本采用 Yosys 0.52 的 `synth -flatten -noabc`，组合深度不能直接换算成器件频率。以上外部工具只用于验收，生成及解释仿真不需要它们。

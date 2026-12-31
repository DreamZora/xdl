# 从 Xumi 到可核对的实际映射

[256×16 转发存储](../experiments/stage39b/Manual.xum)在同一目标上有两种结果。要求一块硬 RAM 时，映射用了 121 个触发器、120 个 LUT4。先展开成直接门图后，实际是 4,160 个触发器、8,099 个 LUT4，没有硬 RAM。两种写法声明的存储位数相同，不能用它判断器件资源或能否放下。

## 要求硬块并回放

从仓库根运行，使用 Linux、procfs、可信的本地 Yosys 0.52 及其相邻的 yosys-abc、Icarus 12.0。以下用 `XUMI_ICE_ROOT` 指定含 `share/yosys/ice40/cells_sim.v` 的安装前缀。

```sh
xumi=target/release/xumi
work=$(mktemp -d)
case_dir=experiments/stage135mapping
set -- "$xumi" mapping experiments/stage39b/Manual.xum \
  --image DATA=experiments/stage36a/data.hex \
  --target experiments/stage52mapping/hx1k.toml --require ram \
  --yosys "$(command -v yosys)" --abc "$(command -v yosys-abc)" \
  --replay "$case_dir/ram.json" --vectors "$case_dir/events.jsonl" \
  --model-root "$XUMI_ICE_ROOT/share/yosys/ice40" \
  --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)" \
  --out "$work/ram"
"$@"
"$@" --check
```

- 输出目录须为新路径。成功后再发布 `design.il`、`ir.json`、`sources.json`、展开后的 `raw.json`、`mapped.json`、`mapped.v` 和 `report.json`。回放另有 `replay.json`。[恢复测试](../experiments/stage135mapping/check.sh)在事件 6 把预期低位改错，工具报出端口、预期和实际值，拒绝交付。
- `--check` 根据当前输入重编译、综合、执行所要求的回放，逐文件比较全部内容，拒绝替换文件、软链接和额外文件，不修改原目录。修改源码、镜像、模型、工具版本或安装路径后应使用新输出目录。
- 只要结构映射时去掉从 `--replay` 到 `--vvp` 的参数，报告 `functional_replay: not_run`。也可以在[单独回放](stage-135-replay.md)时加上独立凭据 `--receipt FILE`，核对合同、网表和激励三个文件。每次工具调用限时 180 秒。映射失败返回 1，诊断前缀为 `E_MAPPING`。
- 旧工具的 `--compiler` 由当前程序自身取代。仍可传 `-P NAME=VALUE`、`--lib FILE`、`--library KEY=FILE`、`--library-root DIR` 和 `--image NAME=FILE`。工具文件显式指定；内建综合流程由 Yosys 调起相邻的 ABC，因此会先核对 `--abc` 是否指向这个程序。

## 读报告时分开看三层

1. `operations` 对照硬件 IR，按实例记录源码位置、运算、形状和模式。要求 `--require ram`、`--require product` 或同时要求两类时使用字级 RTLIL。缺少操作、形状或模式不符直接拒绝。`--logic` 走原生门级 RTLIL，不要求硬块，检查原网表中没有保留字级乘法或存储单元。
2. 比较映射前后全部顶层端口、综合前乘法符号和宽度，或存储读写端口数、字宽和深度。`cells` 是实际映射后的完整单元计数；`matches` 每项对应一个要求的硬块。乘法还要匹配原始位置和两个符号参数。同一特化的两个实例需找到两个硬块。RAM 打包可能丢失原始位置，默认沿用[单一可写 RAM 的保守限制](stage-52mapping.md#判定范围)，拒绝来源有歧义的混合存储、未约定的复制或分解。
3. 从顶层输出跨寄存器反向查到硬块输出，`live_bits` 只统计结构可达的数据位。示例 RAM 查到 16 位；[合同](../experiments/stage135mapping/ram.json)另外核对 11 项直连关系和 19 个完整观察事件，覆盖同址转发、停读写入、零掩码和复位。引脚、写入副作用和数字预期分别判定。没有运行时序或布线检查。

报告同时记录配置、程序和各产物摘要，列出 Yosys `-E` 声明的持久依赖。该清单只覆盖工具报告的文件；例如这里的 Yosys 0.52 未将 RAM 规则表列入 `-E`。归档工具链时需要保留配套的完整数据目录。

## 目标配置和寄存器边界

[版本 1](../experiments/stage52mapping/up5k.toml)用数据指定目标、综合命令、设备、能力、支持的形状及物理输出脚。只接受 `synth_*` 名称和受限参数，不执行包内脚本。版本 2 可以在某项能力下增加以下设置：

- `lowering` 指定 `before` 阶段、`maps` 列表和 `defines` 列表。在两段综合之间执行一次 `techmap`。只允许 Yosys 数据目录内以 `+/` 开头的 Verilog 映射文件和单个 `NAME=VALUE` 宏，不接受任意路径或脚本片段。
- [多银行映射](stage-138.md)在 `capabilities.ram` 下指定 `bank_suffix`，如 [HX8K 配置](../experiments/stage138/device/hx8k.toml)的 `".0.0"`。逐一核对展开路径、字级 `MEMID` 和附加后缀后的物理实例；要求每个逻辑银行对应一个硬块。各端口的实际接线和读写行为仍需单独核验。
- `parameters` 以物理参数名列出必须匹配的整数值，逐个硬块核对。乘法的两个符号参数仍由实际运算决定。

[外寄存器乘法](../examples/stage59/Product.xum)使用独立的乘法降级映射，避免把流水寄存器合并进乘法单元。以两级无符号配置实际得到一个硬乘法、32 个同步复位触发器和 32 个普通触发器，按[旧合同](../examples/stage60/product.json)核对了 22 个事件中的 21 个。首个低电平只作启动。该例的 `links` 为空，未核验直连引脚。

[隔离复测与实际写沿](../experiments/stage135mapping/README.md)给出最小运行命令、依赖、独立预期、首错和恢复条件。

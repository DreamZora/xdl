# 52m　按目标能力保留字级运算

> UP5K 寄存全积可将这里的 `mapped.json` 交给 [iceproduct](stage-53dsp.md#从-xumi-重建)继续布线，核对原始报告缺失的 DSP 内部组合路径。

**需要硬块时显式请求，并对交付的网表验收。** 在 [F34 全积](stage-50.md)中，把乘法先分解到门级会丢失硬块映射机会。同一个问题也适用于[存储](stage-42b.md)。[可选工具](../xumi_tools/mapping/__main__.py)让工程从 TOML 选择目标、支持的形状与资源要求。Xumi 语法、IR 和直接门级含义不变。目标相关的单元名和引脚名均来自配置。

## 用法

从仓库根运行。先构建 Rust 默认程序，另需 Python 3.11+ 和带 yosys-abc 的 Yosys。仅使用可信的本地工具、输入和目标配置。

```sh
cargo build --release --locked
work=$(mktemp -d)
src=experiments/stage51timing/Product.xum
target=experiments/stage52mapping/up5k.toml
python3 -m xumi_tools.mapping "$src" --target "$target" --require product --out "$work/dsp"
python3 -m xumi_tools.mapping "$src" --target "$target" --require product --out "$work/dsp" --check
python3 -m xumi_tools.mapping "$src" --target "$target" --logic --out "$work/gates"
python3 -m xumi_tools.mapping experiments/stdlib/std/XMaskedReadOld.xum -P W=16 -P D=256 \
  --target experiments/stage52mapping/hx1k.toml --require ram --out "$work/ram"
```

最后一条是无镜像标准库的结构检查。下文的 HX1K 仿真另用带初值、旁路和下游寄存器的工程。多文件可加 `--lib`、`--library NAME=FILE`，镜像用 `--image NAME=FILE`。输入为顶层 Xumi 文件。工程依赖锁仍由[项目工具](logical-project.md)负责。

- `--require product` 或 `--require ram` 选择原 `--emit rtlil`，允许同时请求多类。只检查指定类别，未要求的字级操作仍交给综合器。形状不支持、没有对应的 Xumi 运算、实际硬块不足或多出时拒绝，禁止静默改用逻辑。
- `--logic` 选择原 `--emit gates`，不施加硬块要求。四个乘法例和两个存储例均逐字节对照相应的 Rust CLI 直出。
- 正常输出写到新目录，检查失败不发布。目录含源码摘要及绑定 `sources.json`、`ir.json`、`design.il`、展开层次后的 `raw.json`、实际 `mapped.json` 和 `mapped.v`。另有 `report.json` 记录目标文件、编译器、Yosys、ABC、Yosys 依赖文件、镜像和各项产物的摘要。用 `--check` 从当前输入和明确请求重新编译、综合并逐文件比较，不信任旧摘要、不修改旧输出。

## 判定范围

[UP5K](../experiments/stage52mapping/up5k.toml)和 [HX1K](../experiments/stage52mapping/hx1k.toml) 的 `target` 是配置标识，`synth` 和 `options` 决定综合族。每项能力声明硬块类型、输出引脚、可选的无参综合开关、允许的模式和尺寸。乘法的尺寸顺序是 A、B 位宽，另声明两侧符号参数名。RAM 的尺寸顺序是字宽、深度。这里只列验证过的配置，未声明表示当前配置无此保证。

1. 一次 V1 请求取得 IR、来源和选定网表。按实例统计实际使用，同一特化的两个实例计两次。选择某个类别后，整个设计中这一类的每一处使用都必须符合配置。
2. [检查器](../xumi_tools/mapping/__init__.py)核对综合前 `$mul` 的符号、输入和结果宽度，或 `$mem_v2` 的端口、字宽和深度。Yosys 运行结构检查及组合环检查。另比对映射前后接口。
3. 每个请求的运算需有一个实际硬块。乘法还检查两侧符号参数与原始位置，原语引脚须有数据位可沿结构到达顶层输出。连通性计数跨寄存器回溯，无法证明每个位都对结果有影响。RAM 映射会丢失原始位置，当前只接受一份可写 RAM，拒绝混入其他存储。合法的共享、删除、复制、分块优化也可能被这个保守条件拒绝。
4. 结构工具只返回 `mapped`。模型仿真、容量、布线与时序分别核验。目标名和综合族本身不能证明封装、引脚或频率。

## 实际回放

[事前判据](../experiments/stage52mapping/README.md)在 `5eda98a`。使用基线 `11fcf93` 的编译器源码，程序摘要前缀 `363ed866`，Yosys 0.52、Icarus 12。每份映射后 Verilog 使用同一份已核对摘要的 `ice40/cells_sim.v`。核对 Icarus 实际展开的原语类型、数量与 JSON 一致。[六组结果和拒绝记录](../experiments/stage52mapping/results.json)可按[命令](../experiments/stage52mapping/README.md#复跑)重建。两次独立运行的六个交付目录逐文件相同，每次也都通过原地 `--check`。

| 顶层与配置 | 硬块 | 触发器 | LUT4 | 映射后数字仿真 |
| --- | --- | ---: | ---: | --- |
| UP5K 两种 8×8 全积，各自要求乘法 | 1 SB_MAC16 | 32 | 0 | 各穷举 65,536 对 |
| 相同全积，各自直接门级 | 无 | 32 | 147 | 各穷举 65,536 对 |
| HX1K 16×256，要求单块 RAM | 1 SB_RAM40_4K | 121 | 120 | 1,540 拍，3,079 个观察点 |
| 相同存储，直接门级 | 无 | 4,160 | 8,099 | 相同轨迹，超出 HX1K 容量 |

- 乘法使用 [51 的寄存器与台架](stage-51timing.md)，分别按无符号和补码独立求值。硬块有 16 位输出接入下游逻辑。不能从本次功能通过推断 50 MHz 达标，原有内部路径未覆盖和违例仍成立。
- [存储工程](../experiments/stage39b/Manual.xum)用 `read_old` 配显式遮罩旁路，实现同址读新值。检查 4,096 位物理初值与 16 位读写模式，按[既有模型](../experiments/stage39b/shared.py)核对全地址初读、掩码碰撞、停止读时改写、恢复、异址、复位保留和最后一拍。两种输出的逐拍摘要相同。直接门级只报告映射后仿真，未宣称可以放入 HX1K。
- 14 次拒绝包括去掉 DSP 选项、禁止块 RAM、错误能力、宽度 7×8、没有乘法、改变镜像，以及分别在两种设计中修改目标文件、原网表、映射 JSON 和报告。恢复后两套原始交付再次通过。另有[八项离线测试](../experiments/stage52mapping/test_mapping.py)覆盖同数量断线、无关来源、错误符号及替换文件。

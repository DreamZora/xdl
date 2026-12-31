# 54c　用扩展包绑定物理叶

普通 Xumi 模块保留仿真与可综合逻辑。通过公开的逻辑库成员和展开实参选择物理单元。调用者显式传入全部根包，目录顺序、模块短名和实例名都不参与选择。语言与编译器不含厂商分支。

## 写包

从[本地模型包](../examples/stage54bind/local/package.toml)和[外部模型包](../extensions/ice40/register/package.toml)入手。下面的包引用已由调用者加载的公开成员 `local.cells.logic.SampleReg`。包名和成员名区分大小写。模型文件必须显式登记。逻辑库的入口文件及每个成员也必须在所属包的 `[files]` 中登记。

```toml
schema = 1
name = "example.custom"
version = "1.0.0"

[files]
model = "Flip.v"

[bindings.flip]
logical = "local.cells.logic.SampleReg"
device = "lab"
cell = "Flip"
model = "model"
parameters = {}
inputs = { clk = 1, rst = 1, enable = 1, data = 1 }
outputs = { q = 1 }
latency = 1
state_bits = 1
behavior = { kind = "register", clock = "clk", data = "data", enable = "enable", output = "q", edge = "rising", reset = "rst", polarity = "high", reset_value = 0, priority = "reset" }
input_pins = { CK = "clk", CLR = "rst", EN = "enable", D = "data" }
output_pins = { Q = "q" }
```

上例的 `Flip.v` 可复制[示例模型](../examples/stage54bind/local/LabReg.v)并将模块名改为 `Flip`。给下方本地调用追加 `--extension 新包目录 --select example.custom.flip`，两路寄存器会选用新包，组合门仍用本地的 `LabGate`。

- `logical` 为完整逻辑库键加点再加公开模块名。`parameters` 必须给出所有展开后的非负整数，包含默认值。每个特化按逻辑名、器件 ID 和实参查找唯一方案。同一特化的全部实例使用相同实现，各自保存状态。若出现多个候选，用 `--select 包名.绑定名` 消歧。未声明任何绑定的成员沿用 Xumi，已声明但无匹配方案的成员会报错。
- `inputs` 和 `outputs` 分别列出每个逻辑端口的位宽。寄存器用单域同步复位。`edge` 可取 `rising` 或 `falling`，`polarity` 可取 `high` 或 `low`。复位优先，`reset_value` 指定复位常量，`enable` 可省略。下一值为 `data` 或 `enable ? data : stored`，输出必须直接读取该寄存器。`latency` 为 1，`state_bits` 等于数据宽度。
- 组合叶的 `behavior` 形如 `{ kind = "combinational", dependencies = { y = ["flags"] } }`。按每个输出列出 IR 追溯到的所有输入名，无时钟和额外状态。`latency` 和 `state_bits` 均为 0。参见[带参数的组合叶](../examples/stage54bind/local/Gate.xum)。
- `input_pins` 和 `output_pins` 的键为实际单元引脚，值写逻辑端口名、位选择或从最低位到最高位的数组，例如 `F = ["flags[0]", "flags[1]"]`。输入可用 `"0"`、`"1"`、`"!rst"` 和单层等宽按位或，如 `"enable | rst"`。每个输入位至少连接一次，每个输出位恰好一次。可选 `cell_parameters` 给出物理参数，允许非负整数、带位宽的二进制、十进制或十六进制常量字符串及带双引号的简单字符串。
- `model` 指向本包文件 ID。外部模型用 `model_sha256` 替换 `model`，在命令行按完整绑定名传入 `--model`。校验摘要，缺失或不符即失败。模型须能与生成的 Verilog 一起按 Icarus `-g2012` 编译。

## 从仓库根运行

```sh
cargo build --release --locked --bin xumi
python3 -m xumi_tools bind examples/stage54bind/Bank.xum \
  --compiler target/release/xumi --extension examples/stage54bind/local \
  --device lab --out target/bind-lab --verify

cells="$XUMI_ICE_ROOT/share/yosys/ice40/cells_sim.v"
python3 -m xumi_tools bind examples/stage54bind/Bank.xum \
  --compiler target/release/xumi --extension examples/stage54bind/local \
  --extension extensions/ice40/register --device ice40 \
  --select ice40.register.reg \
  --model "ice40.register.reg=$cells" --model "ice40.register.gate=$cells" \
  --out target/bind-ice --verify
```

`--out` 必须为新目录。支持重复 `--extension`、`--lib 文件`、`-P 名称=数值`、`--select` 和 `--model`。绑定工具通过 `--emit source-graph` 核对每条逻辑导入、相对导入和库成员归属。根工程同时加载多个包时，一个包仍须显式声明对其他包的依赖。只有显式根包的公开库成员可以绑定。原始仿真和编译可直接使用 `xumi` 与 `--library`。

默认只做静态核对，`verification.status` 为 `not_run`。仅对可信模型指定 `--verify`，调用 Icarus。组合叶穷举输入，寄存器穷举旧值、复位、可选使能及数据，最多共 16 位。超过上限时拒绝验证。检查有效沿前后和返回沿，输出含未知位即失败。对照通过后再把全部选中模型与真实顶层一起编译。有限回放不能证明任意物理实现的所有隐藏状态。通过功能检查也不能推断综合映射或物理时序。

## 怎样定位

`model.v` 保留编译器的原始 Verilog，`bound.v` 用物理单元替换选中叶的模块体。`binding.json` 含两份文件的 SHA-256、扩展锁、Xumi 来源和下表记录。未声明周期的根时钟仍按每级实际输入引脚追溯，标记为 `unconstrained`。

| 查询对象 | 检查内容 |
| --- | --- |
| `definitions` 按 Rust 特化标识查询 | `source` 与 `at` 定位声明。`binding`、`parameters`、`behavior` 和 `model` 给出选择与受检模型。`pins` 为实际输出的物理引脚表达式。`verification` 给出叶级检查状态与向量数 |
| `instances` 按完整 Xumi 层次查询 | `source` 与 `call` 定位调用处。`connections` 和 `clock` 追溯原始逻辑连线，其中 `connections.*.v` 指向原始 `model.v`。`physical` 和 `rtl_line` 指向 `bound.v` 中的实例与行号 |

格式、访问权限、选择、模型、IR 契约、引脚和仿真失败分别检查 `E_BIND`、`E_EXTENSION`、`E_SELECT`、`E_MODEL`、`E_CONTRACT`、`E_PIN`、`E_SIM`。处理上游编译或输出失败时查看 `E_COMPILE` 或 `E_OUTPUT`。任一步失败都不交付部分结果。

## 验收记录

[双路工程与逐项复测](../experiments/stage54bind/README.md)使用同一份编译器、相同的调用和输入。原工程和重命名工程各跑 48 拍，逐路检查状态，自动与指定实现的 Verilog 一致。另有同名异库工程保留未绑定实现。直接使能的寄存器在旧值 1、复位 1、使能 0 时保持旧值，数据 0 和 1 各错一次。两路各通过 14/16。改用 `enable | rst` 后各通过 16/16，综合后回放一致，全工程的 LUT4 从 219 变为 221，两个寄存器和 10 个进位单元不变。此处只测数字模型和指定综合流程。

```sh
python3 -m experiments.stage54bind --check
python3 -m unittest discover -s experiments/stage54bind -t .
python3 -m experiments.stage54bind --compiler target/release/xumi --ice40 "$cells"
python3 -m experiments.stage54bind.boundaries --compiler target/release/xumi
```

主回归含 24 个拒绝项。[额外边界检查](../experiments/stage54bind/boundaries.py)用两位下降沿、低有效复位、无使能的寄存器通过全部 32 组转移。另拒绝物理沿错误、未登记的库成员、未经声明的跨包逻辑导入和相对导入。补充显式依赖后两个导入样例均可恢复，私有包未出现在根的公开名称中。

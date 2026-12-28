# 54c　用扩展包绑定物理叶

普通 XDL 模块保留仿真与可综合逻辑。通过公开的逻辑库成员和展开实参选择物理单元。调用者显式传入全部根包，目录顺序、模块短名和实例名都不参与选择。语言与编译器不含厂商分支。

## 写包

从[本地模型包](../examples/stage54bind/local/package.toml)和[外部模型包](../extensions/ice40/register/package.toml)入手。下面的包引用已由调用者加载的公开成员 local.cells.logic.SampleReg。包名和成员名区分大小写。模型文件必须显式登记。逻辑库的入口文件及每个成员也必须在所属包的 files 中登记。

~~~toml
schema = 1
name = "example.custom"
version = "1.0.0"

[files]
model = "Flip.v"

[bindings.flip]
logical = "local.cells.logic.SampleReg"
device = "demo"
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
~~~

- 每个绑定的完整名称为包名加点再加绑定名。logical 为完整库键加点再加公开模块名。parameters 必须给出所有展开后的非负整数，包含默认值。按 logical、device、parameters 找唯一方案。多个候选可用 --select 完整名称消歧。未声明任何绑定的成员沿用 XDL。
- inputs 和 outputs 分别列出每个逻辑端口的位宽。寄存器为单域同步复位，edge 可取 rising 或 falling，polarity 可取 high 或 low。复位优先，reset_value 指定精确初值，enable 可省略。支持直接下一值为 data 或 enable ? data : stored，输出必须直接读取该寄存器。latency 为 1，state_bits 等于数据宽度。
- 组合叶的 behavior 形如 { kind = "combinational", dependencies = { y = ["flags"] } }。按每个输出列出 IR 追溯到的所有输入名，无时钟和额外状态。latency 和 state_bits 均为 0。参见[带参数的组合叶](../examples/stage54bind/local/Gate.xdl)。
- input_pins 和 output_pins 的键为实际单元引脚，值写逻辑端口名、位选择或从最低位到最高位的数组，例如 F = ["flags[0]", "flags[1]"]。输入可用 "0"、"1"、"!rst" 和单层等宽按位或，如 "enable | rst"。每个输入位至少连接一次，每个输出位恰好一次。可选 cell_parameters 给出物理参数，允许非负整数、带位宽的二进制、十进制或十六进制常量字符串及带双引号的简单字符串。
- model 指向本包文件 ID。外部模型用 model_sha256 替换 model，在命令行按完整绑定名传入 --model。校验摘要，缺失或不符即失败。模型须能与生成的 Verilog 一起按 Icarus -g2012 编译。

## 从仓库根运行

~~~sh
cargo build --release --locked --bin xdl
python3 -m xdl_tools bind examples/stage54bind/Bank.xdl \
  --compiler target/release/xdl --extension examples/stage54bind/local \
  --device lab --out target/bind-lab --verify

cells="$XDL_ICE_ROOT/share/yosys/ice40/cells_sim.v"
python3 -m xdl_tools bind examples/stage54bind/Bank.xdl \
  --compiler target/release/xdl --extension examples/stage54bind/local \
  --extension extensions/ice40/register --device ice40 \
  --select ice40.register.reg \
  --model "ice40.register.reg=$cells" --model "ice40.register.gate=$cells" \
  --out target/bind-ice --verify
~~~

--out 必须为新目录。支持重复 --extension、--lib 文件、-P 名称=数值、--select 和 --model。输出 model.v 为原始 Verilog，bound.v 为替换叶实现的 Verilog，binding.json 记录包锁、特化定义、实例路径、引脚及核对结果。原始仿真和编译可直接使用 xdl 与 --library，无需运行绑定命令。

默认只做静态核对，verification.status 为 not_run。仅对可信模型指定 --verify，调用 Icarus，组合叶穷举输入，寄存器穷举旧值、复位、可选使能及数据，最多共 16 位。采样有效沿前后和返回沿，输出含未知位即失败。数字模型的有限回放不能证明综合映射、物理时序或所有历史状态。

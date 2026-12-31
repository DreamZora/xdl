# 用 xumi bind 交付物理实现和模型

把同一份 [Bank](../examples/stage54bind/Bank.xum) 交给 RTL 使用者和数字验证人员时，用 `xumi bind` 一次生成逻辑与绑定后的 Verilog、SystemVerilog、实际选中的模型副本和来源报告。命令复用编译器的[扩展可见性、选择和硬件契约](stage-55.md#55c-物理绑定)，按公开成员、器件和完整特化参数选择；同一特化的两个实例共享实现，寄存器状态各自独立。

## 交付与验证

从仓库根运行。输出必须是新目录，成功时打印其中的 `binding.json`。只交付文件不需要外部工具。包清单中的 `model` 必须引用已登记的文件；如果清单用 `model_sha256` 固定了外部文件，即使不仿真也要传入匹配的 `--model 包名.绑定名=文件`。

```sh
xumi=target/release/xumi
set -- examples/stage54bind/Bank.xum --extension examples/stage54bind/local
"$xumi" bind "$@" --device lab --out target/bank-design

# 仅对可信模型和工具做数字回放。两个程序都必须显式指定。
iv=$(command -v iverilog)
vvp=$(command -v vvp)
"$xumi" bind "$@" --device lab --out target/bank-checked \
    --verify --iverilog "$iv" --vvp "$vvp"

# 两个单元由同一份外部模型提供。按每个绑定校验，编译时只加载一次。
cells="$XUMI_ICE_ROOT/share/yosys/ice40/cells_sim.v"
"$xumi" bind "$@" --extension extensions/ice40/register --device ice40 \
    --model "ice40.register.reg=$cells" --model "ice40.register.gate=$cells" \
    --verify --iverilog "$iv" --vvp "$vvp" --out target/bank-ice
```

多个实现匹配同一特化时，重复传入 `--select 包名.绑定名` 消歧。可沿用 `--extension-lock`、`--lib`、`--library`、`--library-root`、`-P`、`--timing` 和 `--image`。找不到实现、违反契约、模型缺失或内容不符分别看 `E_SELECT`、`E_CONTRACT`、`E_MODEL`。输出先写入临时目录，核对源码、包锁、模型和已验证的 RTL 后再交付；修复失败原因后可以复用原输出路径。

## 从实例定位到真正的连线

[旧工具](stage-54bind.md#怎样定位)的 `xumi-physical-bind-v1` 报告仍按 `instances` 查询。以 `Bank.left.stage` 为例：

- `definition` 指向 `definitions` 中的绑定、参数、时序行为和 `pins`。其中 `model.path` 是模型原路径，`model.sha256` 是所用内容摘要，`model.file` 指向交付目录下实际用于验证的副本。模型须能独立编译。
- `connections` 追溯调用点及 `model.v`、`model.sv` 的原始端口位置。`bound_connections` 则定位到 `bound.v`、`bound.sv`，不能把替换前后的行号混用。`rtl_line` 与 `sv_line` 标明物理单元的实例行。
- `sha256` 保留两份 Verilog 文件，新增 `sv_sha256` 记录两份 SystemVerilog 文件。`physical_verification` 和每项 `verification.status` 默认是 `not_run`。两个格式都实际通过才写 `passed`。每项 `cases` 是每个格式分别跑过的用例数。

单独使用 `xumi TOP --device … --emit binding` 仍得到 `xumi-cell-bindings-v1` 静态报告。带 `--device` 的 `--sim` 和 `--events` 仍执行 Xumi 行为，均未启动物理模型。

## 怎样读回放结果

`--verify` 在 Linux 上用原生进程监督器运行 Icarus，每次调用限时 30 秒。先用 `-g2005` 和 `-g2012` 分别独立解析两种设计，只有未加载物理模型的语法检查允许未定义的单元。然后将所选模型与两种实际绑定文件分别按 `-g2012` 完整展开到顶层，兼容带默认端口值的 SystemVerilog 模型，再逐个特化执行叶级回放。工具和输入须受信，监督器不是安全沙箱。

- 组合叶穷举输入，和对应的逻辑 RTL 对照。寄存器和流水线穷举旧状态、同步复位、可选使能和新数据，另以独立移位队列核对沿前、沿后、保持有效电平时改变控制以及返回沿。每次转移后继续推进，观察每个隐藏级。穷举总位数上限 16，不含时钟，超出时报 `E_SIM`。
- 引脚宽度等问题看 `E_PIN`。行为首差给出 RTL 格式、绑定名、源码、实例、从零计的 `case`、输出、预期值和实际值。时序检查另报 `pulse`（第 0 次为复位）和 `phase`（`before`、`after`、`hold`、`return`）。将 [iCE40 包](../extensions/ice40/register/package.toml)副本中的 `enable | rst` 改成 `enable`，静态合同仍能匹配，回放在 `case=12 pulse=2 phase=after` 报 `q expected=0 actual=1`：旧值为 1，复位时关闭使能，硬件没有清零。
- 叶级数字对照和真实顶层展开不涵盖任意系统激励、综合后等价或物理时序。[隔离验收](../experiments/stage133bind/README.md)另用独立四拍输入回放两个顶层状态路径。Icarus 12.0 实测每种格式覆盖 16 组寄存器转移和 4 组组合输入，四份交付 RTL 各核对 7 次采样；反转采样沿与交换位序分别在第 3 号、第 1 号组合检出。外部 iCE40 数字模型也通过 16 和 4 组。另用以下命令复测[双路流水和低有效复位下降沿](stage-58.md)，每个格式分别通过 256、512 组。

```sh
for name in Tagged Falling; do
    "$xumi" bind "examples/stage58/$name.xum" --extension examples/stage58/local \
        --device lab --out "target/bind-$name" --verify --iverilog "$iv" --vvp "$vvp"
done
cargo test --locked --test native_bind --test extension_binding --test extension_scope --test extension_session
```

# 55　直接把扩展包目录交给 xumi

**编译与解释共用同一个程序和同一组路径。** 第 54 阶段需要工程工具先把包转换成源码绑定。现在构建系统可把一个或多个本地目录直接交给 Rust `xumi` 驱动。普通 Xumi 为行为模型。指定器件后，还能对支持的物理叶生成 Verilog 或 SystemVerilog。新厂商与自研 IP 都只需提供包。未修改语言、标准库或硬件 IR 的语义。

## 从仓库根运行

默认 release 无需 LLVM、Python 或厂商 SDK。下面只用[工程包](../examples/stage54bind/local/package.toml)和[四拍输入](../examples/stage54bind/short.jsonl)。第一拍复位，随后分别写两路，末拍关闭使能并同时复位。两路都应清零。乘法始终保留普通 Xumi 实现。

```sh
cargo build --locked --release --bin xumi
xumi=target/release/xumi
top=examples/stage54bind/Bank.xum
local_dir=examples/stage54bind/local
"$xumi" "$top" --extension "$local_dir" --sim examples/stage54bind/short.jsonl
"$xumi" "$top" --extension "$local_dir" --device lab --emit sv
```

现在保留顶层和逻辑包，再指定[另一份实现](../extensions/ice40/register/package.toml)。锁定两个目录后生成绑定报告和 RTL。去掉 `--device ice40` 即可恢复可移植输出，传入目录不会自动替换单元。

```sh
set -- --extension "$local_dir" --extension extensions/ice40/register
"$xumi" "$@" --emit extension-lock -o target/bank.lock
set -- "$top" "$@" --extension-lock target/bank.lock --device ice40
"$xumi" "$@" --emit sv -o target/Bank.sv
"$xumi" "$@" --emit v -o target/Bank.v
"$xumi" "$@" --emit binding -o target/Bank.binding.json
```

[Bank](../examples/stage54bind/Bank.xum) 中的 `import local.cells.logic as Cells` 对应包名 `local.cells` 加导出键 `logic`。[索引](../examples/stage54bind/local/Logic.xum)列出允许使用的模块。两路 `SampleReg` 共享一个寄存器定义，各自持有独立状态。`Gate[W=2]` 使用一个 LUT。检查报告中的 `instances` 可从路径定位两个寄存器、时钟和引脚，`rtl_line` 与 `sv_line` 分别指向 Verilog 和 SystemVerilog 的单元实例。`sha256` 对应使用相同注释选项时的两份输出。报告没有执行外部数字仿真，`physical_verification` 为 `not_run`。

## 选择路径与任务

| 输入 | 接口与范围 |
| --- | --- |
| 普通源码库 | [`--library-root DIR`](stage-54roots.md) 按逻辑全名查找索引。已有精确映射可用 `--library KEY=FILE`，单模块可用 `--lib FILE`。目前标准库也显式指定根 |
| 工程或厂商扩展 | `--extension DIR` 可重复，直接读 `DIR/package.toml`。[最小清单](stage-54contract.md#最小包)可只登记文件与导出库。`[dependencies]` 相对清单指定其他包目录。命令行路径相对当前工作目录 |
| 工程清单、根包重命名、外部适配器 | [工程工具](stage-54project.md)仍可独立使用。原生入口使用包原名，源码内可用 `as` 起局部别名。依赖下载、版本选择、安装和脚本执行均留给外部工具 |
| 逻辑输出或仿真 | `--emit` 选择 `sv`、`v`、`rtlil` 或 `gates`，与 `--sim`、`--events` 共用已核对的源码。可选 ORC 仍受[原有支持范围](stage-7d3.md)限制 |
| 物理输出 | `--device ID` 选取根包声明的实现，只支持双 RTL 与 `--emit binding`。多个实现匹配时用可重复的 `--select PACKAGE.BINDING` 指明，例如 `--select ice40.register.reg`。请求物理 RTLIL、逻辑映射或不支持的组合报 `E_SELECT` |
| 带器件选择的仿真 | `--device ID --sim …` 或 `--events …` 先检查所选实现，再执行 Xumi 行为并明确提示范围。物理模型、综合和实际引脚另做[独立验证](stage-55eda.md) |

不从顶层旁边、当前目录或全局缓存猜测包。提供路径的工具可以自行安排下载和缓存。`[tools]` 登记的脚本只参与内容核对，`xumi` 不会运行。DSP 映射与布局、RAM 和 I/O、PLL 仍使用[显式的目标任务](stage-54.md#从任务选择入口)。仅加载包不会启动这些任务。

## 55a 与 55b 的可重现输入

- [加载器](../src/extensions/registry.rs)核对包原名、版本、文件身份、导出冲突及循环，重用菱形依赖，限制递归深度为 128。`--emit extension-lock` 可以不提供顶层。锁记录从当前目录到各包的相对路径、依赖、清单及登记文件摘要。搬移后保留相对布局。`--extension-lock FILE` 需要同时提供目录，内容变化报 `E_LOCK`。直接使用工具生成的锁，支持 Rust 和 Python 写出的中文路径。重复键、非约定编码或内容变化都会拒绝。包锁不覆盖顶层、测试输入、外部 EDA 安装或未随包交付的模型。
- [逐边检查](../src/extensions/scope.rs)验证公开成员与直接依赖，包括未实例化的模块。顶层不能借用传递依赖。相对导入、裸模块、同一文件的其他路径均不授予额外权限。文件身份的硬链接检查在 Unix 上验证。编译输出禁止覆盖已登记的输入。单独制锁仅核对包，真正编译或仿真时再核对源码图与电路。
- [`--session-v1`](../tests/extension_session.rs) 每个请求传完整 `extensions` 数组和可选的 `extension_lock` 文件路径，支持输出 `extension-lock`。失败请求不应使成功缓存失效或泄露权限。每次重新读取并核对包，即使全部硬件定义都可复用。该入口只提供逻辑视图。带扩展的 `capture` 尚不支持，旧 `--session` 也不接收扩展，均明确拒绝。

向 `target/release/xumi --session-v1` 输入以下一行可同时获取包锁与四拍结果。

```json
{"version":1,"top":"examples/stage54bind/Bank.xum","extensions":["examples/stage54bind/local"],"emit":["extension-lock"],"sim":"examples/stage54bind/short.jsonl"}
```

## 55c 物理绑定

按公开逻辑成员、器件与完整特化参数选择。未登记实现的逻辑成员保持原样。已登记却没有匹配、存在歧义、显式选择落空或整图没有可用物理叶都会拒绝。相对文件名相同、模块名相同都不足以取得该逻辑身份。

[声明](../src/extensions/schema.rs)和[展开结果](../src/extensions/contract.rs)必须一致。首版核对无状态组合叶的输出依赖，或单级同步寄存器的位宽、状态、边沿、复位、使能、延迟和实际时钟。检查依赖集合不能证明真值表一致。物理端口只能使用受限的逐位连接和表达式。寄存器仍按原逻辑在时钟沿采样旧值，物理生成由[公共 RTL 输出器](../src/rtl/cells.rs)完成。超出实例映射容量时显式失败。[第 58 阶段](stage-58.md)补充共用控制、等延迟的多路同步流水线。其他多级状态需单独定义并核实。

本例中的逻辑复位优先于使能。iCE40 包把 `E` 接到 `enable | rst`，仅直连 `enable` 会让关闭使能时的复位失效。[实际回放](stage-55eda.md#哪些错接会被漏掉)每路检出 2/16 组错误。另一次仅改外部模型的边沿，逻辑检查仍通过 192 个事件，物理回放发现 48 处错误。两对 LUT 输入同时交换时，64 组功能仍全部正确，综合网表查出 4 个端点偏差。

## 55d 验收与复测

[隔离测试与开销](stage-55install.md)覆盖默认版和 LLVM 21 版、两层私有依赖、48 拍、96 个事件和 4,096 拍计算。默认程序增加 866,744 字节。两个精确库绑定改为根包并附加清单与权限检查后，重复请求同一份 SV 的中位耗时由约 0.10 ms 变为 0.39～0.41 ms。无包对照和在已有包上额外验锁均未触发两轮筛查。不能用这些时间判断仿真内核速度。

[第 56 阶段](stage-56.md)继续定位目录深度的影响，并在同等检查下复测 Linux 上的热请求。

[双 RTL 与独立网表](stage-55eda.md)覆盖两个工程自定义目标、iCE40 和 XC7，保留四类错接或错沿。这里验证数字行为与实际引脚，未重新运行器件时序或实板。UP5K 自动布局的[十组对照](stage-54dsp.md#为什么原版自动布局未达标)另列。

```sh
cargo test --locked --test extension_scope --test extension_session --test extension_binding
cargo build --locked --release --bin xumi
cargo build --locked --release --bin xumi --features llvm-orc --target-dir target/orc
sh experiments/stage55/recheck.sh target/release/xumi target/orc/release/xumi
```

[联合脚本](../experiments/stage55/recheck.sh)从仓库根运行，仅对可信程序和包执行。需 Python 3.11+、Linux、bubblewrap、Icarus、Yosys 与对应数字模型，见[环境与独立配对复测](../experiments/stage55install/README.md)及[模型目录](stage-55eda.md#从仓库根复测)。部署普通编译和解释无需这些测试工具。

整体验收采用 `cargo fmt --check`、`cargo test --locked --all-targets` 和 `cargo clippy --locked --all-targets -- -D warnings`，另建 `llvm-orc` 版。两版分别通过 469 和 488 项常规测试，各补跑 10 项默认跳过的规模、存储和性能测试。第 5 阶段实测 52 项，额外两份 RTL 各核对 36 个配置、3,746 组向量、190 组嵌套和 38 组位宽样例。修订 `37ea4dd6` 干净检出用 `python3 -m experiments.stage34 --jobs 6` [回归 554 个模块共 2,317 项](../experiments/stage55/python.json)。这些数量包含共用对照，不相加估计独立覆盖。

# 14 · 工程组织、依赖与独立编译

[F14](language-feedback.md) 属于工程工具。验收目标是让另一个工程能够复用同一份模块和依赖说明，复查单元接口、私有改动、错误与恢复。Xumi 仍按模块声明名绑定，同一硬件层次下不允许两个模块同名。包名只在工程工具中标记归属和版本。

## 本地清单与锁

[双源仲裁示例](../experiments/stage14/xumi.toml) 把 [RoundRobinTx](../examples/round_robin/xumi.toml) 用到的 Grant、Fifo2 和 UartTx 分成三个包。[serial](../experiments/stage14/serial.toml) 和顶层都使用 [queue](../experiments/stage14/queue.toml)。保留原来的参数、时序与逐拍预期，硬件源文件不变。

- 沿用[最小清单](../experiments/project_manifest/README.md)的 `version = 1`、`top`、`source`、`libs`、`timing`、`params` 与 `tests`。允许无测试的单元。只有根工程选择可选的 `[target]`，复用 [9a](stage-9a.md) 的本地解析器与模型。路径相对声明它的清单，允许引用相邻目录。只打开可信本地工程，不下载依赖、不执行包命令。
- 每个包的 `[package]` 指定 `name` 和精确三段数字 `version`。调用方在 `[dependencies]` 写 `queue = { path = "queue.toml", version = "1.0.0" }`。同一文件的共同依赖只加载一次。拒绝缺件、循环、名称或版本不合、同名异源、重复文件和未知字段。
- Python 3.11+ 可用 `from xumi_tools.project import resolve, ProjectError`。调用 `resolve(path)` 得到顶层、绝对源码路径、全部显式库、约束、参数和测试。编辑器可在未完成的 Xumi 上解析清单。调用 `project.verify_lock()` 单独校验清单同名的 `.lock`。编辑后重新解析。
- 锁中保存根的直接依赖、各包相对路径、版本、依赖与清单及所有声明文件的 SHA-256，另保存选定目标包。根的源码、参数与测试属于工作区修改，不要求重新锁定。锁用于核对本地内容，不能证明来源可信。

清单复测用 `python3 -m unittest experiments.stage14.test_manifest`。五项测试覆盖现有 Rig、目标包与搬移后的菱形依赖，另查错版、成环、重名、缺件、未知字段和过期锁。

## 独立单元与交付

从仓库根运行，需 Python 3.11+ 和 Rust Xumi。编译器路径由命令行给出，清单不能指定程序或额外参数。

```sh
cargo build --release --locked
python3 -m xumi_tools.project experiments/stage14/xumi.toml --inputs --locked
python3 -m xumi_tools.project experiments/stage14/xumi.toml --compiler target/release/xumi --locked --cache target/packages
python3 -m xumi_tools.project experiments/stage14/rig/xumi.toml --compiler target/release/xumi --locked --cache target/packages
python3 -m xumi_tools.project experiments/stage14/xumi.toml --compiler target/release/xumi --unit serial --emit signature
```

- `--inputs` 只报告声明和内容摘要，状态为 `not_run`。需要同时验证锁时加 `--locked`。编译时有模块依赖或已有锁即自动验证，`--locked` 还要求旧式平面工程提供锁。初次固定或有意更新依赖时，用 `--write-lock` 替换 `--locked`，完整构建成功后原子写入。不能只编一个子包就改整份锁。
- 输入按相对位置复制到空目录，再解析核对。每个包单独调用 Rust `--session-v1`，只提供该包的源码、私有 `libs` 和可达依赖。包的参数、约束与测试适用于该包作为顶层的构建。上层仍按实际参数展开，按上层约束检查。`--unit serial` 在核对工程输入后只构建 serial 和 queue。包的 `source` 导出唯一的公开模块。按实际项目 IR 逐条查实例边，禁止直接引用其他包的私有模块或未直接声明的传递依赖。
- 默认报告列出各单元的输入键、重建或复用、签名、产物摘要及所有用例的检查计数。用 `--emit ir|signature|sv|v|timing` 选取一个产物输出。Python 调用 `build(manifest, compiler, cache=..., locked=True)` 获得 `report` 和 `artifacts`。测试默认用隐式沿，`--events` 将整次构建的测试改用显式事件。每行都要给出完整 `expect`，另核对可选的 `before` 和末尾检查计数。
- 默认冷构建。指定 `--cache` 后，单元键包含编译器字节、模式、包身份与传递输入记录。复用时核对键与产物校验和，损坏报 `E_CACHE`。只使用可信本地缓存。编译或重放失败时不写待发布缓存，修正后可在原目录再编。允许同一单元保留多个旧快照，清理由使用者决定。
- 独立编译交付可复用的单元签名、IR、两种 RTL、L0 报告与测试结果。调用者发生失效时仍从源码编译其完整依赖闭包，未实现二进制链接。私有定义改变会连带重查调用者。检查的范围限于当前参数真实展开的实例，未使用的私有模块主体和其他参数取值没有由此得到验证。

## 实测与反例

清单解析 `73ef53a`、构建 `bddfe04`、锁差异定位 `51c20ed`。本轮使用 Python 3.14.4 和冻结的 XDL 0.6.0（SHA-256 为 `86616c44124b1c0c820d260913182ef73a1aecfe1633dbf60ae38d7e0201af2f`）。[清单测试](../experiments/stage14/test_manifest.py)与[编译测试](../experiments/stage14/test_build.py)共 16 项通过，原清单 11 项回归通过。复测时用待验编译器替换下列路径。

```sh
XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/stage14 -t .
XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/project_manifest -t .
```

两份包化工程均与原清单的逐拍回放摘要一致。仲裁工程共四个单元，[Rig](../experiments/stage14/rig/xumi.toml) 共六个，均含顶层。从前者切到后者只复用 queue 和 serial。原有八份清单均能生成产物，其中仲裁、Rig、Pipe、目标演示、9b、10、11 分别检查 35、96、101、2、48、6、4 个样本或事件。10 使用 `--events`，targets7 未声明测试，只验证编译。编辑缓冲区与格式化另见[编辑验收](stage-14-editor.md)。

| 修改 | 实际结果 |
| --- | --- |
| 仲裁顶层插入一行注释，随后撤回 | 修改仅重建顶层，撤回后四个单元全部复用。顶层语法损坏时可单独构建 serial 和 queue |
| queue 的 `valid_in & ready` 交换操作数 | 原锁报 `E_LOCK`，指出变更的 FIFO 文件。主动重锁后重建 queue、serial 和顶层，grant 复用 |
| [lanes](../experiments/stage14/rig/lanes.toml) 的私有 EdgeDetect 交换按位与的两个操作数，再引用不存在的名字 | 第一次只重建 lanes 和顶层，lanes 签名不变。错误在第 9 行报 `E_NAME`。修复回初始版本并显式重锁后六个单元全部复用 |
| 把 Grant 的 `prefer_b` 取反 | 冷暖均在第 9 拍沿后发现 `source_b` 期望 0、实际 1。失败未发布新缓存或锁，恢复原文件后四个单元全部复用 |
| 缺少直接声明、跨包调用私有模块、删掉 serial 对 queue 的声明、放入同名 Fifo2 | 前两项报 `E_VISIBILITY`。后两项由 Rust 报 `E_MODULE`，serial 独立检查时不能借用顶层的另一份依赖 |
| 损坏缓存中的 SV，或修改目标包声明的脚本文件 | 分别报 `E_CACHE` 和 `E_LOCK`。目标脚本只作为输入字节参与校验 |

上述编辑与切回对照独立冷构建的顶层 IR、签名、两种 RTL、时序报告，以及全部单元的签名、摘要和轨迹计数。私有叶与仲裁故障逐项比对诊断。缓存命中数不代表加速比例，未测吞吐或延迟。

另用 Icarus 12.0 单独解析两工程的两种 RTL，Yosys 0.52 检查结构，四个产物均通过。此处未重跑 RTL 行为、综合后回放或器件时序。以下命令核对仲裁，检查 Rig 时将前两行分别改为 `manifest=experiments/stage14/rig/xumi.toml` 与 `top=Rig`。

```sh
manifest=experiments/stage14/xumi.toml
top=RoundRobinTx
python3 -m xumi_tools.project "$manifest" --compiler target/release/xumi --locked --emit sv > target/project.sv
python3 -m xumi_tools.project "$manifest" --compiler target/release/xumi --locked --emit v > target/project.v
iverilog -g2012 -t null -s "$top" target/project.sv
iverilog -g2001 -t null -s "$top" target/project.v
yosys -q -p "read_verilog -sv target/project.sv; hierarchy -check -top $top; proc; check -assert"
yosys -q -p "read_verilog target/project.v; hierarchy -check -top $top; proc; check -assert"
```

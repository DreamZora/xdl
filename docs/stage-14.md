# 14 · 工程组织、依赖与独立编译

[F14](language-feedback.md) 属于工程工具。验收目标是让另一个工程能够复用同一份模块和依赖说明，复查单元接口、私有改动、错误与恢复。XDL 仍按模块声明名绑定，同一硬件层次下不允许两个模块同名。包名只在工程工具中标记归属和版本。

## 本地清单与锁

[双源仲裁示例](../experiments/stage14/xdl.toml) 把 [RoundRobinTx](../examples/round_robin/xdl.toml) 用到的 Grant、Fifo2 和 UartTx 分成三个包。[serial](../experiments/stage14/serial.toml) 和顶层都使用 [queue](../experiments/stage14/queue.toml)。保留原来的参数、时序与逐拍预期，硬件源文件不变。

- 沿用[最小清单](../experiments/project_manifest/README.md)的 `version = 1`、`top`、`source`、`libs`、`timing`、`params` 与 `tests`。允许无测试的单元。只有根工程选择可选的 `[target]`，复用 [9a](stage-9a.md) 的本地解析器与模型。路径相对声明它的清单，允许引用相邻目录。只打开可信本地工程，不下载依赖、不执行包命令。
- 每个包的 `[package]` 指定 `name` 和精确三段数字 `version`。调用方在 `[dependencies]` 写 `queue = { path = "queue.toml", version = "1.0.0" }`。同一文件的共同依赖只加载一次。拒绝缺件、循环、名称或版本不合、同名异源、重复文件和未知字段。
- Python 3.11+ 可用 `from xdl_tools.project import resolve, ProjectError`。调用 `resolve(path)` 得到顶层、绝对源码路径、全部显式库、约束、参数和测试。编辑器可在未完成的 XDL 上解析清单。调用 `project.verify_lock()` 单独校验清单同名的 `.lock`。编辑后重新解析。
- 锁中保存根的直接依赖、各包相对路径、版本、依赖与清单及所有声明文件的 SHA-256，另保存选定目标包。根的源码、参数与测试属于工作区修改，不要求重新锁定。锁用于核对本地内容，不能证明来源可信。

清单复测用 `python3 -m unittest experiments.stage14.test_manifest`。五项测试覆盖现有 Rig、目标包与搬移后的菱形依赖，另查错版、成环、重名、缺件、未知字段和过期锁。

## 独立单元与交付

从仓库根运行，需 Python 3.11+ 和 Rust XDL。编译器路径由命令行给出，清单不能指定程序或额外参数。

```sh
cargo build --release --locked
python3 -m xdl_tools.project experiments/stage14/xdl.toml --inputs --locked
python3 -m xdl_tools.project experiments/stage14/xdl.toml --compiler target/release/xdl --locked --cache target/packages
python3 -m xdl_tools.project experiments/stage14/rig/xdl.toml --compiler target/release/xdl --locked --cache target/packages
python3 -m xdl_tools.project experiments/stage14/xdl.toml --compiler target/release/xdl --unit serial --emit signature
```

- `--inputs` 只报告声明和内容摘要，状态为 `not_run`。需要同时验证锁时加 `--locked`。编译时有模块依赖或已有锁即自动验证，`--locked` 还要求旧式平面工程提供锁。初次固定或有意更新依赖时，用 `--write-lock` 替换 `--locked`，完整构建成功后原子写入。不能只编一个子包就改整份锁。
- 输入按相对位置复制到空目录，再解析核对。每个包单独调用 Rust `--session-v1`，只提供该包的源码、私有 `libs` 和可达依赖。包的参数、约束与测试适用于该包作为顶层的构建。上层仍按实际参数展开，按上层约束检查。`--unit serial` 在核对工程输入后只构建 serial 和 queue。包的 `source` 导出唯一的公开模块。按实际项目 IR 逐条查实例边，禁止直接引用其他包的私有模块或未直接声明的传递依赖。
- 默认报告列出各单元的输入键、重建或复用、签名、产物摘要及所有用例的检查计数。用 `--emit ir|signature|sv|v|timing` 选取一个产物输出。Python 调用 `build(manifest, compiler, cache=..., locked=True)` 获得 `report` 和 `artifacts`。测试默认用隐式沿，`--events` 将整次构建的测试改用显式事件。每行都要给出完整 `expect`，另核对可选的 `before` 和末尾检查计数。
- 默认冷构建。指定 `--cache` 后，单元键包含编译器字节、模式、包身份与传递输入记录。复用时核对键与产物校验和，损坏报 `E_CACHE`。只使用可信本地缓存。编译或重放失败时不写待发布缓存，修正后可在原目录再编。允许同一单元保留多个旧快照，清理由使用者决定。
- 独立编译交付可复用的单元签名、IR、两种 RTL、L0 报告与测试结果。调用者发生失效时仍从源码编译其完整依赖闭包，未实现二进制链接。私有定义改变会连带重查调用者。检查的范围限于当前参数真实展开的实例，未使用的私有模块主体和其他参数取值没有由此得到验证。

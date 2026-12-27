# 14 · 工程组织、依赖与独立编译

[F14](language-feedback.md) 属于工程工具。验收目标是让另一个工程能够复用同一份模块和依赖说明，复查单元接口、私有改动、错误与恢复。XDL 仍按模块声明名绑定，同一硬件层次下不允许两个模块同名。包名只在工程工具中标记归属和版本。

## 本地清单与锁

[双源仲裁示例](../experiments/stage14/xdl.toml) 把 [RoundRobinTx](../examples/round_robin/xdl.toml) 用到的 Grant、Fifo2 和 UartTx 分成三个包。[serial](../experiments/stage14/serial.toml) 和顶层都使用 [queue](../experiments/stage14/queue.toml)。保留原来的参数、时序与逐拍预期，硬件源文件不变。

- 沿用[最小清单](../experiments/project_manifest/README.md)的 `version = 1`、`top`、`source`、`libs`、`timing`、`params` 与 `tests`。允许无测试的单元。只有根工程选择可选的 `[target]`，复用 [9a](stage-9a.md) 的本地解析器与模型。路径相对声明它的清单，允许引用相邻目录。只打开可信本地工程，不下载依赖、不执行包命令。
- 每个包的 `[package]` 指定 `name` 和精确三段数字 `version`。调用方在 `[dependencies]` 写 `queue = { path = "queue.toml", version = "1.0.0" }`。同一文件的共同依赖只加载一次。拒绝缺件、循环、名称或版本不合、同名异源、重复文件和未知字段。
- Python 3.11+ 可用 `from xdl_tools.project import resolve, ProjectError`。调用 `resolve(path)` 得到顶层、绝对源码路径、全部显式库、约束、参数和测试。编辑器可在未完成的 XDL 上解析清单。调用 `project.verify_lock()` 单独校验清单同名的 `.lock`。编辑后重新解析。
- 锁中保存根的直接依赖、各包相对路径、版本、依赖与清单及所有声明文件的 SHA-256，另保存选定目标包。根的源码、参数与测试属于工作区修改，不要求重新锁定。锁用于核对本地内容，不能证明来源可信。

清单复测用 `python3 -m unittest experiments.stage14.test_manifest`。五项测试覆盖现有 Rig、目标包与搬移后的菱形依赖，另查错版、成环、重名、缺件、未知字段和过期锁。

# xumi.toml 工程重放实验

按[工程验收条件](../../docs/roadmap-review.md#工程验收条件)固定一次构建需要的输入，并在空目录用 Rust 编译器重放。入口使用 Python 3.11+ 标准库的 `tomllib`，不改变 `xumi` 自身的依赖或 CLI。这里验证工程输入和解释器结果，不用于编译性能计时。

## 从仓库根运行

```sh
cargo build --locked --release
python3 -m experiments.project_manifest experiments/hierarchy_probe/rig/xumi.toml --compiler target/release/xumi
python3 -m experiments.project_manifest experiments/project_manifest/pipe/xumi.toml --inputs
XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/project_manifest -t .
python3 -m experiments.project_manifest.fixtures --compiler target/release/xumi
```

- [Rig 清单](../hierarchy_probe/rig/xumi.toml)使用八个源文件、两份时序声明和四路事件输入。首轮重放截取[独立参考](../hierarchy_probe/rig.py)的前 96 拍，每路各发完整一帧，核对四根串行线和低电平计数。完整 769 拍、两种 RTL、综合与冷热编辑仍由原来的 `experiments.hierarchy_probe.rig` 检查。
- [Pipe 清单](pipe/xumi.toml)在 `--inputs` 下只冻结输入，状态为 `not_run`。末行的 `fixtures` 需 Icarus，先用两个独立队列生成沿前和沿后预期，再与[手写顶层](../hierarchy_probe/Chain.v)连接的 Xumi 导出 FIFO 做 Verilog-2001 独立解析及 101 拍重放。包括一个复位拍，32 次收发、12 拍阻塞、28 次同拍收发。
- 单测覆盖搬移目录和打乱库与时序文件顺序、未声明文件、缺件、重名、参数、约束与测试的独立变更、错误后修复、错误顶层和不完整重放。默认使用 `target/release/xumi`。

下方命令要求 [Pipe](../hierarchy_probe/Pipe.xum) 直接通过 101 拍的 Xumi 重放。基线 `f1590b822245` 在第 6 行报 `E_NAME`，此时验收失败。[互连专项](../hierarchy_probe/README.md)另测反向声明顺序、两种 RTL、综合后网表与真实组合环。

```sh
python3 -m experiments.project_manifest experiments/project_manifest/pipe/xumi.toml --compiler target/release/xumi
```

## 清单字段

| 字段 | 含义 |
| --- | --- |
| `version = 1` | 实验格式版本。未知字段、重复键和不支持的版本会报错 |
| `top`、`source` | 顶层模块名称及其唯一 `.xum` 源文件。名称由编译后的 IR 复核 |
| `libs`、`timing` | 可选的 `.xum` 库文件和 `.xumt` 约束文件数组。按相对路径排序，传给 `--lib` 和 `--timing` |
| `[params]` | 可选的顶层自然数参数覆盖，例如 `DIV = 3`。经 `-P` 传入，最终实参见 `hierarchy` |
| `[tests]` | 每项为用例名和相对 `.jsonl` 路径，至少一项。每个测试独立运行 `--sim`，每行必须给出完整 `expect`，可加沿前 `before`。无测试命令或插件执行 |

所有文件相对清单所在目录解析，可引用相邻目录。只对可信工程使用。读取声明文件的实际内容，按共同目录结构复制到临时目录。没有文件名通配或目录扫描，相同解析路径重复声明会报错。仅声明库却未被顶层引用时，仍记录库内容，只有实际展开的特化进入 `hierarchy`。

输出为 JSON。每个输入的 SHA-256 见 `inputs.sha256`。规范化后的文件名、内容摘要与对应配置按硬件、约束、测试三部分进入 `inputs.digests`。这三个值仅描述各类输入，具体重建范围需由增量会话另行验证。完整重放还记录编译器版本与文件摘要、IR 和 L0 时序报告摘要、主钟、实例依赖、每条测试的拍数和输出摘要。退出成功且状态为 `passed` 要求所有测试逐拍比对及末尾检查计数通过。命令失败时保留首条诊断并非零退出。器件、原语和工具选择从 [9a](../../docs/stage-9a.md) 开始接入。

## 可选目标包

原有清单可增加以下三项。路径相对清单，必须同时指定。无该表时保持原有接口。

```toml
[target]
device = "device.toml"
primitive = "cell.toml"
toolchain = "tools.toml"
```

各包采用相同的声明方式。所有文件路径相对于各自包。下面是一个例子。

```toml
schema = 1
kind = "primitive"
name = "demo-cells"
version = "1.0.0"
libs = ["model"]

[files]
model = "Buffer.xum"

[requires]
common = { path = "common.toml", version = "1.2.0" }

[config]
cell = "BUF"
```

- `kind` 对应目标角色，依赖包也可以是 `support`。每个包名只允许对应同一份文件。`[requires]` 按名称和三段数字版本精确匹配，不下载、不自动升级、不扫描目录。
- `libs` 是 `[files]` 中声明的 Xumi 文件键，解析后并入工程 `--lib`。其余文件不会自动执行。可选的 `[config]` 内容必须能表示为 JSON。具体参数、可用工具与外部资源的兼容性由调用方校验。
- `--inputs` 报告 `inputs.target`，含三个入口及全部包、依赖、配置和文件 SHA-256。三个目标摘要分别覆盖各自入口可达的包。换行为模型同时影响硬件输入。改包注释也会改变包摘要。只使用可搬移的可信本地文件，复制后再解析一次，拒绝依赖不一致的快照。
- Python 入口为 `from experiments.project_manifest.targets import resolve`，调用 `t = resolve(manifest_path)` 读取选择，`t.primitive.config` 为参数表，`t.primitive.files` 为文件键到绝对路径的字典。`t.lock()` 返回本次解析冻结的相对路径记录。编辑后重新解析。清单重放只执行明确传入的 Xumi 编译器，其他工具由对应实验另行启动。

# 20b · 用名字导入 Xumi 源码库

调用方写库的逻辑键，工程负责指定库索引的位置。库作者仍然用普通 Xumi 文件定义模块，按[源码库教程](source-libraries.md#从零创建库)决定哪些成员公开。用户库和试用库遵守同样的规则。`std` 没有自动加载或保留的含义。

库只导出模块。记录、枚举、方向接口和纯函数保留在各自的模块内。同库中若有多个模块遵循同一条规则，可将逻辑封装为 `private` 模块，再由各使用方显式例化。规则可能独立变化时，保留[局部实现](stage-92-sharing.md#反向试验)。

## 运行一个例子

[组合调用](../examples/std/Blend.xum)使用三个库。库名和成员名统一小写，多词用下划线分隔。以下是其中两项。旧工程按[改名表](../stdlib/README.md#组件改名与迁移)更新。

```xumi
import std.numeric
import std.bits as bit_ops

// 在模块体内
inst rnd = numeric.round_even[W = W, F = F](data_in = data_in)
inst mix = bit_ops.mask_merge[W = B](prior = prior, replacement = rnd.rounded, mask = mask)
```

[索引](../stdlib/std/bits.xum)决定成员的可见性和位置。成员路径相对于索引。

```xumi
library bit_ops {
    export mask_merge from "mask_merge.xum"
    export select_range from "select_range.xum"
}
```

在仓库根用默认构建即可运行。第三条命令检查六个样本，最后一条展示实例和源码位置。

```sh
cargo build --locked --release
target/release/xumi examples/std/Blend.xum --library-root stdlib --emit sources
target/release/xumi examples/std/Blend.xum --library-root stdlib --sim examples/std/blend.jsonl
target/release/xumi examples/std/Blend.xum --library-root stdlib --emit sv
```

去掉映射会在第 1 行报 `E_IMPORT`。把索引和成员按原布局整体移动时，只需改映射。单独移动成员时只改索引。已有工程可继续使用 `import Trial from "../../experiments/stdlib/trial.xum"` 或 `--lib`。同一成员只能归属于一个库，不能同时通过两个索引纳入同一份工程。

## 名字、身份与边界

| 名字 | 谁决定 | 作用 |
| --- | --- | --- |
| `std.bits` | 工程 | 库在该次构建中的身份，区分大小写。一个或多个点分段，每段按 `[A-Za-z_][A-Za-z0-9_]*` 解析 |
| `bit_ops` | 索引作者 | 库声明名，允许与键和文件名不同。旧式路径导入继续核对这个名字 |
| `bit_ops` | 当前模块 | 文件局部简称。`import common.math` 默认使用 `math`。开发版可直接写 `import std.bits`，调用 `bits.mask_merge`，或保留旧别名。若末段是保留字，用 `import common.module as cells` 这样的显式简称 |
| `mask_merge` | 库作者 | 公开模块，外部只能通过导入的限定名实例化。库内部可以直接引用私有模块 |
| 包名及版本 | 工程清单 | 选择依赖和核对版本。一个包可以提供或使用多个库 |

- 每个模块在 `module` 前单独导入。简称不传给子模块，不能重名或隐藏循环。不提供通配导入、自动重导出或隐式搜索。
- 两份索引均可声明 `library math`，只要分别绑定到不同的键。例如 `left.math` 和 `right.math` 中的 `sum` 生成 `left$math$$sum` 和 `right$math$$sum`。改简称不改变模块身份。切换实际映射必须重新核对来源。
- 同一构建中，两个不同模块可以分别按相对路径和逻辑键引用同一索引。编译器只读一次，并以实际使用的逻辑键作为身份。同名库的识别与导入顺序无关。多包工程还需遵守[各包单独验锁的约束](logical-project.md)。
- CLI 重复传 `--library KEY=PATH`，每个键只绑定一次。路径相对于工作目录，也可用绝对路径。两个实际使用的键不能指向同一索引。只加载可达的库，未用映射也受到输出覆盖保护。默认编译不读环境中的库路径或清单，不联网。
- `--emit sources` 只检查声明头和导入关系，不能代替完整编译。逻辑库文件有 `key`，`bindings` 逐条列出 `source`、`line`、`column`、`key`、`local`、`path` 和 `library`。纯路径工程沿用原有报告格式。

## 外部构建工具直接调用

目录布局符合逻辑键时，可以一次给出整个[源码根](stage-54roots.md)。例如下面的命令只在 `stdlib/std/bits.xum` 查找 `std.bits` 的索引，再按索引读成员。显式相对导入仍相对于声明文件。传入多个根时，若不同路径同时命中同一键，构建会列出冲突文件并失败。精确绑定优先，指定文件缺失时不会回退到目录。

```sh
target/release/xumi examples/std/Blend.xum --library-root stdlib --emit source-graph
target/release/xumi examples/std/Blend.xum --library-root stdlib --sim examples/std/blend.jsonl
```

当文件布局不对应逻辑名，或调用方已经选定索引，可按下面的方式传精确映射。

构建系统可以直接传参，编译和解释共用同一份绑定。这里从仓库根取得路径，再进入临时目录调用 `xumi`，不依赖当前目录中的工程清单或包管理器。调用者传入 [Lower](../experiments/logical_project/workspace/low/Lower.xum) 直接导入的 `common.math`，以及 [Leaf](../experiments/logical_project/workspace/lib/Leaf.xum) 导入的 `basic.ops`。每个参数是一个独立的字符串，路径中可以有空格。

```sh
set -eu
xumi="$PWD/target/release/xumi"
src="$PWD/experiments/logical_project/workspace"
out=$(mktemp -d)
cd "$out"
printf '%s\n' '{"inputs":{"a":12,"b":7},"expect":{"lo":3}}' > inputs.jsonl
set -- "$src/low/Lower.xum" --library "common.math=$src/lib/math.xum" \
    --library "basic.ops=$src/normal/ops.xum"
"$xumi" "$@" --emit sources > sources.json
"$xumi" "$@" --emit sv > Lower.sv
"$xumi" "$@" --sim inputs.jsonl
```

实测 `lo=3`，解释器检查 1 个样本。切换为 `alternate/ops.xum` 且把预期值同步改为 4，得到 4。省略 `basic.ops` 映射时，即使工作目录里有 `xumi.toml` 和 `basic/ops.xum`，编译和解释都在 `Leaf.xum:1:8` 返回 `E_IMPORT`。构建工具可以通过 `sources.json` 收集实际导入的源码和绑定，另外跟踪本身提供的清单、模型、配置与工具版本。

单模块用 `--lib FILE`，逻辑库用可重复的 `--library-root DIR` 或 `--library KEY=FILE`。对于声明了模型、依赖或物理实现的包，另用 [`xumi --extension DIR`](stage-55.md) 指定目录。需要工程清单或根包别名时可用[工程工具](stage-54project.md)。

## 工程、会话和工具

在[工程清单](../experiments/logical_project/workspace/low/xumi.toml)的 `[libraries]` 下写 `"common.math" = "../lib/math.xum"`，使用引号保留点号。此处路径相对于各自的清单。每个包声明所用的库。工程工具另查未使用索引的内容、实际导入的所有成员和锁。以下命令需要 Python 3.11+。

```sh
python3 -m xumi_tools project experiments/logical_project/workspace/xumi.toml --compiler target/release/xumi --locked
```

V1 请求用 `library_roots` 数组传入目录，用 `libraries` 对象传入键到路径的映射。未保存内容用 `overlays`，故障捕获用 `capture`，两者分开使用。捕获包同时保存映射和所需源码。Rust 宿主通过 `load_mapped_imports_at` 提供读取函数，调用 `source_manifest_with_libraries` 检查头部，或用 `Project::build_with_libraries` 完成编译。内存接口按逻辑路径核对，文件系统身份由宿主检查。

[方案对照](stage-20a.md)记录搬移成本和硬件回放。[编辑器](logical-editor.md)、[工程锁与增量](logical-project.md)和[可选 Git 获取](stage-20e.md)分别说明操作与限制。回归覆盖[同名及改绑](../tests/logical_libraries.rs)、[命令行与会话](../tests/logical_session.rs)。

```sh
cargo test --locked --test logical_libraries --test logical_session --test source_libraries --test import_session
```

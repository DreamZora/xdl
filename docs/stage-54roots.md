# 54b　显式库根与来源图

调用方可以一次传入供多个库使用的目录。Rust 编译、解释和会话按同一套规则选择索引，语言、硬件 IR 和库内可见性规则不变。目录选择的依据见[54a](stage-54paths.md)，库的写法见[逻辑导入](logical-libraries.md)。

## 从仓库根试用

[MaskedPick](../examples/std/MaskedPick.xdl) 写 `import std.bits as B`。指定根 `stdlib` 后，工具检查 [stdlib/std/bits.xdl](../experiments/stdlib/std/bits.xdl)。这里的 `B` 只在源文件中使用。换成自定义库时同样只需给出根目录，也可精确指定任意布局下的索引。

```sh
cargo build --locked --release --bin xdl --target-dir target/p54/rs
xdl=target/p54/rs/release/xdl
"$xdl" examples/std/MaskedPick.xdl --library-root stdlib --emit sources
"$xdl" examples/std/MaskedPick.xdl --library-root stdlib --sim examples/std/MaskedPick.jsonl
"$xdl" examples/std/MaskedPick.xdl --library std.bits=stdlib/std/bits.xdl --emit source-graph
printf '%s\n' '{"version":1,"top":"examples/std/MaskedPick.xdl","library_roots":["stdlib"],"emit":["sources","source-graph"]}' | "$xdl" --session-v1
```

第二条 `xdl` 命令检查四组向量。单次 CLI 的两种来源输出只检查声明和依赖，无需展开。V1 在同一请求里先检查设计，再返回所选产物。

## 怎样选择索引

1. 每遇到逻辑导入，先查精确绑定 `--library KEY=FILE` 或 V1 的 `libraries`。该键已绑定就不探测任何根，读不到指定入口直接报错。未用键无需存在。
2. 否则按完整键构造每个根下的唯一候选。例如 `common.math` 只尝试 `根/common/math.xdl`。命令行可重复传 `--library-root DIR`，V1 用 `library_roots` 字符串数组。相对根以进程工作目录为基准。工作目录本身要显式写 `.`。不自动查引用文件旁、工具目录、包缓存、目录清单或短文件名。
3. 路径按导入图的词法规则去掉 `.` 与可折叠的 `..`，相同路径一次请求只探测一次。重复传同一路径无影响。多个不同路径即使内容相同也拒绝，包含经符号链接分别抵达的路径。根顺序不能选中另一份电路。
4. 唯一命中后读取索引，沿公开、私有成员和传递导入继续。每层都需要本次调用提供的绑定或根。显式 `import Blocks from "blocks.xdl"` 仍相对于导入文件，索引内成员相对于索引。`--lib FILE` 仍传单个源码。Rust 不加载工程清单 `xdl.toml`，不获取、选版、安装或执行包。[`--extension DIR`](stage-55.md) 单独处理显式包目录中的声明。
5. 没有命中时 `E_IMPORT` 标注导入位置与尝试路径。有歧义时 `E_LIBRARY` 列出冲突文件。索引位置是目录、悬空文件链接或不可读取时返回 `E_IO`。输出 `-o` 保护已加载的输入和本次探测未命中的候选，防止本次输出让下一次导入出现歧义。

[解析器](../src/project/imports.rs)通过 `load_imports_with_resolver` 遍历声明头，文件读取与候选探测由调用方提供。[驱动层](../src/session/libraries.rs)负责选择路径。每个请求的最终映射同时交给项目检查和来源导出。

## 工程工具如何跟踪依赖

只需要锁定来源时继续用 `--emit sources`。已有 `xdl-sources-v1` 保留原格式。每条逻辑导入在 `bindings` 中给出 `key` 和 `path`，不区分由目录或精确绑定选中。监控目录变化时，构建工具须保留根配置。对没有精确绑定的每个键，按同一规则重新计算各根下的候选，包括当时不存在的文件。仅监控 `files` 会漏掉另一个根新添的同名索引。

需要检查依赖边界时用独立的 `--emit source-graph`，格式为 `xdl-source-graph-v1`。三组数组始终存在，空值为 `[]`。

| 字段 | 归属与用途 |
| --- | --- |
| `files` | 延续来源清单的路径、摘要、名字和可见性。每个库成员额外有 `owner`，直接指向索引的 `path`。独立模块和索引本身省略此字段 |
| `bindings` | 每次逻辑导入的 `source`、`line`、`column`、`local`、`library`、`key`、`path` |
| `relative_bindings` | 每次显式文件导入，字段同上，省略 `key`。行列指向带引号的路径。同一索引另有逻辑导入也保留这一条边 |

例如，工程工具可用 `source` 找到导入者，再查 `owner` 确认所属索引，最后按该索引所在包的规则审查目标路径。不要依据库声明名猜测归属，同名库可以有各自的私有成员。

## 编辑和回放

`--session` 每次按启动时指定的根重新探测。V1 每行是完整请求，省略 `library_roots` 或传 `[]` 均清空本次根列表。绝对路径 `overlays` 可以提供尚未保存的索引或成员，也可能引入同名冲突。修复后下一次热构建结果须与干净构建相同。

V1 的 `capture` 和 `overlays` 仍互斥。对可捕获的错误，只要探测过根，[错误包](../src/session/v1/bundle.rs)就增加 `library_candidates`，记录每条候选路径与存在性，连同请求和文件清单校验。没有探测的包沿用原格式。普通 `--replay-bundle` 仅使用包内文件与探测记录。加 `--verify-files` 才检查磁盘，候选增删也会触发 `E_STALE`。

一个重放反例是根 `src` 和 `src/common` 分别给 `common.math` 和 `math` 算出同一个 `src/common/math.xdl`。首次实现曾在回放时重复消费同一记录，将原有的库身份冲突误报为 `E_BUNDLE`。修复后两种回放都重现初始的 `E_LIBRARY`，见[测试](../tests/logical_session.rs)与 `620b9f68`。

## 从仓库根复测

```sh
cargo test --locked --target-dir target/p54/rs --test library_roots --test logical_session --test source_graph --test replay_bundle
```

[CLI](../tests/library_roots.rs)、[会话](../tests/logical_session.rs)、[两种清单](../tests/source_graph.rs)及[离线回放](../tests/replay_bundle.rs)合计 28 项在 Linux 通过，包括两个 Unix 符号链接反例。实现节点为 `186c9a1f`、`0623d246`、`620b9f68` 和 `4325f221`。最后一个节点默认特性的全目标测试通过 435 项，另用 release 逐项运行 10 项默认跳过的测试并通过。格式与 Clippy 严格检查通过。[第五阶段](stage-5.md)完整检查通过 52 项，补充检查中两种 RTL 各通过 36 种配置、3746 组向量。耗时见[单独配对测量](stage-54perf.md)。

以下探针同时导入当时 14 个标准库索引，得到 64 个文件，其中 49 个是库成员。目录与精确绑定的十种输出逐字节相同。传入旧版 `c960e7ba` 程序还可核对其支持的九种输出，本次全部相同。该探针只验证选择、归属和输出稳定性，未实例化所有组件。

```sh
# 可将 OLD_XDL 设为旧版 release 程序的路径
python3 - <<'PY'
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory
import json, os

xdl = "target/p54/rs/release/xdl"
keys = {"std." + p.stem: p for p in sorted(Path("stdlib/std").glob("*.xdl"))
        if p.read_text().lstrip().startswith("library ")}
exact = [t for key, p in keys.items() for t in ("--library", f"{key}={p}")]
with TemporaryDirectory() as folder:
    top = Path(folder) / "Check.xdl"
    top.write_text("".join(f"import {k} as I{i}\n" for i, k in enumerate(keys)) +
                   "module Check(in d: bit, out y: bit) { drive y = d }\n")
    for name in ("sources", "source-graph", "sv", "v", "rtlil", "gates", "map", "netmap", "signature", "ir"):
        args = [top, "--emit", name]
        current = check_output([xdl, *args, "--library-root", "stdlib"])
        assert current == check_output([xdl, *args, *exact]), name
        if name != "source-graph" and os.getenv("OLD_XDL"):
            assert current == check_output([os.environ["OLD_XDL"], *args, *exact]), name
        if name == "source-graph":
            graph = json.loads(current)
            assert set(keys) == {b["key"] for b in graph["bindings"]}
            print(len(keys), len(graph["files"]), sum("owner" in f for f in graph["files"]))
PY
```

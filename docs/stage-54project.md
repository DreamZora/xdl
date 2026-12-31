# 54b　工程中的源码根、扩展目录与依赖锁

普通源码库可在每份 `xumi.toml` 中声明 `library_roots`。只有根工程可以选择扩展目录 `extensions`。两种目录独立，均须显式指定。编译和仿真共用同一个 `xumi` 程序和已核验的源码选择。目录参数详见 [Rust 入口](stage-54roots.md)，对接物理单元另见 [54c](stage-54bind.md)。

## 先跑一个工程

以下命令从仓库根运行，需要 Python 3.11+ 与默认 Rust 程序。先从调用目录指定[本地扩展包](../examples/stage54bind/local/package.toml)，再改为从清单指定同一目录。两次构建复用同一份锁，生成的 Verilog 逐字节相同。这里用的是包内普通 Xumi 模型，未启用物理替换或包内脚本。

```sh
cargo build --locked --release --bin xumi
set -eu
work=$(mktemp -d)
cp examples/stage54bind/Bank.xum "$work/"
cp -R examples/stage54bind/local "$work/cells"
printf '%s\n' 'version=1' 'top="Bank"' 'source="Bank.xum"' > "$work/xumi.toml"
python3 -m xumi_tools project "$work/xumi.toml" --compiler target/release/xumi \
    --extension "$work/cells" --write-lock --emit v > "$work/first.v"
printf '%s\n' 'extensions=["cells"]' >> "$work/xumi.toml"
python3 -m xumi_tools project "$work/xumi.toml" --compiler target/release/xumi \
    --inputs --locked > "$work/inputs.json"
python3 -m xumi_tools project "$work/xumi.toml" --compiler target/release/xumi \
    --locked --emit v > "$work/second.v"
cmp "$work/first.v" "$work/second.v"
test -s "$work/first.v"
```

若已在清单声明，可重复传 `--extension DIR` 添加其他包。命令行路径相对调用目录或为绝对路径，清单内路径相对该清单。重复目录、同名不同来源、缺失包以及重名导出会失败，目录顺序不决定绑定。程序接口 `xumi_tools.project.resolve(..., compiler=xumi, extensions=[...])` 和 `build(..., extensions=[...])` 接收同样的目录列表。仅检查输入时，包含导入的工程仍需 `--compiler` 获取真实来源图。

## 用清单控制范围

以下片段说明三种可同时使用的输入。源码库按完整逻辑名定位。扩展目录只读 `package.toml` 和已登记的依赖与文件。调用方负责获取、选版和安装。

```toml
version = 1
top = "Top"
source = "src/Top.xum"
library_roots = ["lib", "../generated"]
extensions = { board = "./cells", "vendor.ip" = "../external" }

[libraries]
"common.math" = "pinned/arithmetic.xum"
```

- `import common.math as Math` 优先使用已有精确绑定。未精确绑定的 `import common.bits as Bits` 只检查两个根下的 `common/bits.xum`。找不到或找到不同候选都拒绝。显式相对导入仍相对声明文件。不会自动搜索源码旁、调用目录或系统包缓存。
- 每个工程单元只使用自己的根和精确绑定。先按单元检查，随后以实际键和路径链接。子工程不能从同级单元借根或从根工程继承扩展。不同单元将同一键指向不同索引时拒绝合并。
- `extensions = ["./cells", "../external"]` 使用包本名。换成上表中的别名写法后，若本地包导出 `logic`，工程源码写 `import board.logic as Cells`。别名替换根工程可见的前缀。一个索引在同一设计中只能有一个逻辑键。若另一个包也按本名导入它，建议保留共享包本名，在各模块中用 `as` 缩写。
- 扩展 A 要访问 B，须在 A 的 `[dependencies]` 中以 B 的原名指定目录。只传 A 时，A 可按 B 原名导入其公开索引，根工程不能直接导入 B。若根工程也使用 B，则直接选择 B。即使传入 A 和 B，A 也不可省略对 B 的声明。A → B → C 不能替代 A → C 的直接声明。相对路径同样检查，不能用它绕开依赖或导入另一包的内部索引。
- 同一包内可相对导入内部索引。所有索引和成员都须出现在各自所属包的 `[files]`，包括私有或未实例化成员。缺少登记时整次构建失败，不会更新锁。包的工具与物理绑定不会因一次普通编译被执行。

## 实现与验证

[工程入口](../xumi_tools/project/manifest.py)继续兼容旧 `[target]` 和原锁格式。旧目标读取已移到[正式工具](../xumi_tools/project/targets.py)，旧实验路径保留转发。时序与派生时钟工具同样可以脱离实验目录运行。

普通导入以 `--emit sources` 确认实际选择。带扩展的构建使用 `--emit source-graph`，以索引归属和两类导入边执行[权限检查](../xumi_tools/project/scopes.py)。工程工具在查询图时提供内部依赖所需的候选键，逐条检查调用者后才向编译和仿真传入实际绑定。报告中的 `libraries` 包含内部已用的键，直接可见的包以 `extensions.roots` 为准。

`xumi.lock` 记录实际选择的索引与成员、每单元定义的根，以及显式扩展闭包中的清单、文件摘要、路径和版本。先重新解析再查缓存，新增候选冲突在缓存命中前拒绝。仅修改私有工具脚本也会使旧锁失效。重新核验并写锁后，普通编译可复用未受影响的结果。活动模型编辑须重建。工程及依赖一起搬迁并保持相对布局时可复用锁。性能证据见 [54f](stage-54perf.md)。

```sh
python3 -m unittest discover -s experiments/stage54project -t .
python3 -m unittest discover -s experiments/logical_project -t .
python3 -m unittest discover -s experiments/project_manifest -t .
```

[专测](../experiments/stage54project/)共 21 项。可用 `XUMI_COMPILER` 指定候选程序。只复制工具及输入，用 Python `-E -S` 运行外部工程，双格式 RTL 与直接精确绑定输出一致，两组组合激励均核验通过。只选择顶层扩展的两包工程完成 8 次解释器采样。其余用例覆盖新候选歧义与移除恢复、相对导入越界、间接依赖、未登记成员、私有文件硬链接冒用、别名冲突、迁移、旧目标同图和脚本编辑后的缓存复用。

两项独立时序测试中的映射检查需要设置 `XUMI_LIBERTY` 并提供对应的综合和时序工具。缺失时该项跳过。具备环境时，单钟三角各覆盖 82/82 项，派生时钟检查覆盖 4/4 项，双钟整机仍为 `not_run`。

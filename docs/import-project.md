# 从 Xumi 导入本地库的工程构建

## 接口和验收条件

[独立编译](stage-14.md)已能校验清单显式列出的包与源文件。模块头引入本地库后，仅按 `source` 和 `libs` 复制会漏掉索引与子模块。缓存若仍只比较清单显式输入，改私有实现也可能复用旧产物。验收时要同时检查以下三层。

1. **来源**。清单只声明原来的顶层和显式库。让 Rust 用 `--emit sources` 给出文件集合与公开性，保留库声明、已使用的模块、未实例化的私有模块和递归依赖。复制后再核对集合和内容。无导入的旧工程不要求编译器支持这个选项。
2. **归属**。多个包可以共享同一份源码库。清单里另一个包的私有模块不能通过重写导入索引直接使用。仍按展开后的实例边检查工程边界，库内可见性由 Rust 绑定。
3. **失效**。改变库体、只改索引、改未用模块、损坏私有叶、恢复、搬移工程，各自比较冷构建、复用、锁与真实回放。另核对资源和时序工具是否识别过期输入。保留旧清单的锁格式和独立编译入口。

## 如何使用

[PipeAdd 工程](../experiments/import_project/design/xumi.toml) 只列顶层和两份约束。[顶层](../experiments/import_project/design/PipeAdd.xum) 导入 [Arithmetic](../experiments/import_project/design/math/arithmetic.xum)，其中的 Sum 通过私有 Leaf 做加法，另导入 [Bits](../experiments/import_project/design/bits.xum) 组合进位与低四位。两层索引、四个成员与顶层共七个 Xumi 文件。Spare 没有实例，仍是构建输入。声明语法见[源码库](source-libraries.md)，工程工具需 Python 3.11+ 和支持导入的 Rust Xumi。

```sh
cargo build --release --locked
export XUMI_COMPILER=target/release/xumi
manifest=experiments/import_project/design/xumi.toml
python3 -m xumi_tools.project "$manifest" --inputs --compiler "$XUMI_COMPILER" --locked
python3 -m xumi_tools.project "$manifest" --compiler "$XUMI_COMPILER" --locked --cache target/import-cache
python3 -m xumi_tools.project "$manifest" --compiler "$XUMI_COMPILER" --emit sv > target/PipeAdd.sv
python3 -m xumi_tools.resources "$manifest" --compiler "$XUMI_COMPILER"
python3 -m xumi_tools.timing "$manifest" --compiler "$XUMI_COMPILER" --target examples/stage10/xumi.toml --export-only --out target/import-sdc
```

最后一行需要新的或空的输出目录。只导出 SDC 时 STA 状态为 `not_run`。实际分析的工具和模型见[时序复测](stage-15.md)。[资源报告](stage-15-resources.md)可另加 `--synth all`。

- `--inputs` 仅枚举与校验输入。有导入时须带 `--compiler` 读取 Rust 的头部图。Python 用 `resolve(path, compiler=compiler)`，可从 `project.imports` 读取去重后的导入路径，`project.libs` 仍只列需要传给 `--lib` 的模块。原来的 `resolve(path)` 可读编辑中的清单，有导入却未指定编译器时，取完整记录会报 `E_SOURCES`。
- `--write-lock` 用于首次固定或有意更新依赖。单纯从源码导入允许在尚无锁时直接构建。已有锁、显式 `--locked` 或存在 `[dependencies]` 时校验锁。根的导入项记录在 [xumi.lock](../experiments/import_project/design/xumi.lock) 的 `imports`，各依赖包分别记录自己的导入。路径相对根清单，锁包含内容摘要、库名、成员名、类型与公开性。旧工程无需重写锁。
- 工具只在顶层或显式库的首个有效词为 `import` 时调用 Rust 的 `--emit sources`。按单元收集全部文件，核对实际字节、复制到临时目录、再次解析，再按已核对的输入查缓存。导入图错误直接报出。独立包的私有文件不能通过其他库索引暴露。复制前核对文件身份，防止硬链接在复制后变成两个互不相关的文件。只使用可信本地工程、编译器和缓存。
- 缓存按整个单元的传递输入失效，包括未实例化的成员。命中时仍要检查文件与依赖图。库声明允许引用相邻目录，搬移时应保留相对布局。清单没有声明的目录不会被扫描。未使用模块的头部与字节被记录，不能据此断言它的实现通过了展开或仿真。

## 验证记录

实现 `66faa84`、私有别名复查 `b1c6e97`、资源与时序接入 `c78c472`。Linux 上以 Python 3.14.4、XDL 0.6.0（SHA-256 为 `232f83e4cd8e2ea932051c7f20b742b1de314ee5851e39032c6b1d89f689195e`）、Yosys 0.52 和 OpenSTA 2.0.17 复测。设置 `XUMI_LIBERTY` 指向[固定版本](stage-15.md)的三角 SG13G2 Liberty 目录后，以下四组分别通过 13、16、12 和 11 项。未设置该变量时，导入组跳过外部综合与 STA 联测，原时序组也会跳过模型测试。

```sh
python3 -m unittest discover -s experiments/import_project -t .
python3 -m unittest discover -s experiments/stage14 -t .
python3 -m unittest discover -s experiments/resource_checks -t .
python3 -m unittest discover -s experiments/stage15 -t .
```

| 路径 | 核对结果 |
| --- | --- |
| [快照与缓存](../experiments/import_project/test_project.py) | 搬到带空格的目录可复用。交换叶加法的操作数会重建。仅改库索引、未使用的 Spare 或传递索引均触发 `E_LOCK`，显式更新后重建，随后可复用。两个包共享一份库，改同一叶时两包和调用者一起重建 |
| 失败与恢复 | PipeAdd 使用[原六个显式事件](../examples/stage10/events.jsonl)。私有 Leaf 引用未知名时报 `E_NAME` 并定位叶文件。将加数 `b` 改为 `a` 后，在第 4 个事件首次发现 `sum` 期望 29、实际 30。两次冷暖诊断一致，均未发布新缓存或锁，撤回后复用旧产物 |
| [跨目录用例](import-usage.md) | Widen、AlarmPanel、AudioMeter 的原有向量分别通过 4、8、10 个样本。两库的 Channel 定义分别保留。切回 Widen 命中原缓存。缺叶、直接访问私有模块、经硬链接或符号链接重新导出包私有文件均拒绝 |
| [来源核验](../experiments/import_project/test_sources.py)与[旧报告](../experiments/import_project/test_reports.py) | 拒绝重复、缺失、内容过期的来源记录。仅改 Spare 后，四份输出摘要未变，旧资源报告仍报 `E_STALE_REPORT`。仅改索引注释后，源文件和工程清单入口都拒绝旧时序报告 |

PipeAdd 的 SV、Verilog-2001、字级 RTLIL 与直接门级 RTLIL 经通用综合均为 13 个触发器。按 10 ns、单主钟、无复位和本例的端口预算，快、典型、慢角各覆盖 82/82 项，最小延迟检查的最差裕量分别为 0.127701、0.164045、0.187212 ns，最大延迟检查分别为 9.386134、9.073384、8.533904 ns。重建复核同一报告通过。此处的行为重放只测解释器。通用综合计数和映射后的 STA 不能替代综合后行为重放、布线寄生或器件签核。

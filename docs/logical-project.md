# 20c 与 20d · 工程清单中的逻辑库

[54b 工程目录入口](stage-54project.md)在原有 `[libraries]` 基础上增加按单元声明的 `library_roots` 和根工程选择的 `extensions`。有扩展时用 `--emit source-graph` 检查每条逻辑与相对导入的权限。下文保留精确文件绑定的验收方法。

## 验收前约定

沿用第 19 阶段的[本地源码库](source-libraries.md)和[工程锁](import-project.md)。库名与本地文件位置可以分别维护。工程工具传入对应关系，Rust 完成导入和绑定。入口不改写 Xumi，不搜索目录，不运行第三方脚本。

| 项目 | 要核对的行为 |
| --- | --- |
| 20c 清单 | `[libraries]` 中的 `"common.math" = "../lib/math.xum"` 按所在清单解析。跨包同键同路径可复用，同键异源拒绝。每个单元只能直接使用自己的映射，不能借用调用者或兄弟包的声明。保留原 `libs` 与路径导入 |
| 20c 锁与缓存 | 记录每个单元的逻辑键、相对索引路径和内容摘要，纳入传递输入。搬移、同名实现切换、故意失败、切回均对照独立冷构建。修改私有叶、缺件、错误映射及旧锁都须可定位。无新字段的旧锁保持可用 |
| 20d 外部工具 | 检查直接使用源码和清单两种入口。资源与时序报告必须能识别库映射变化与过期产物。分开核对编译、回放、综合与时序覆盖。不把只导出约束记为实际 STA |

## 从工作区开始

带初值的 ROM、RAM 可以在声明包中增加 [images 表](stage-31b.md)，由工程统一锁定与传递。

[工作区顶层](../experiments/logical_project/workspace/xumi.toml) 通过 `[dependencies]` 选择 [low](../experiments/logical_project/workspace/low/xumi.toml) 和 [high](../experiments/logical_project/workspace/high/xumi.toml) 两个本地包。包仍按名称、版本与清单路径核对。两个包各自声明同一份算术库和底层实现。

```toml
[libraries]
"common.math" = "../lib/math.xum"
"basic.ops" = "../normal/ops.xum"
```

- [Lower](../experiments/logical_project/workspace/low/Lower.xum) 写 `import common.math as Calc`，实例用 `Calc.Sum`。[Upper](../experiments/logical_project/workspace/high/Upper.xum) 省略简称，实例用 `math.Sum`。两个名字都绑定到 [Arithmetic](../experiments/logical_project/workspace/lib/math.xum) 的同一个公开模块。私有 [Leaf](../experiments/logical_project/workspace/lib/Leaf.xum) 使用 `basic.ops`。顶层只需要自己的 `common.pack` 和两个包的公开模块。
- TOML 点分键要加引号，每段用 ASCII 字母或下划线开头，后续可含数字。值必须是相对于所在 TOML 的本地 `.xum` 文件。实际调用的简称不能使用保留字，末段为保留字时显式用 `as`。键、库内声明名、局部简称和包名分别核对。
- 工程工具按包单独调用 Rust `--emit sources`，只传本包的库表。缺少直接声明或库成员所需的传递键时，不能从父包或兄弟包借用。多个包可选同键同路径。即使两个文件内容相同，同键指向不同路径也报 `E_LIBRARY`。跨包实际引用同一索引时应统一库身份，包括各包使用旧路径或逻辑键的选择。仍支持在同一设计中混用不同库的相对导入和逻辑导入。
- 整机编译合并各包的映射传给 V1 的 `libraries`。Python 的 `resolve(manifest)` 可取 `local_libraries` 和合并后的 `libraries`，值为绝对路径。完整记录用 `resolve(manifest, compiler=compiler)`。生成的 [xumi.lock](../experiments/logical_project/workspace/xumi.lock) 和缓存按选定顶层的相对布局记录。包记录包含实际绑定边。根的行号与局部别名仍可编辑，根锁定映射路径、内容、是否使用及导入集合。未用的显式映射要求索引存在并锁定索引字节，不追查未加载的成员。实际导入的库则连未实例化的成员也纳入摘要。
- 无逻辑映射时沿用[原锁与命令](import-project.md)。已有锁、存在工程包依赖或显式 `--locked` 时校验锁。初次选择或主动更新依赖用 `--write-lock`，完整构建成功后发布。独立单元 `--unit low` 可以使用原锁，不能单方面改写它。新入口不负责下载或执行包内程序。

从仓库根执行，需 Python 3.11+ 和当前 Rust 编译器。单文件模式可直接用 `xumi Top.xum --library common.math=lib/math.xum`，额外映射重复传 `--library`，路径相对当前工作目录或用绝对路径。资源与时序也接受同一组参数。用 TOML 时在清单中填写所有映射，命令行不覆盖。

```sh
cargo build --locked --release
export XUMI_COMPILER=target/release/xumi
p=experiments/logical_project/workspace/xumi.toml
python3 -m xumi_tools.project "$p" --compiler "$XUMI_COMPILER" --locked --inputs
python3 -m xumi_tools.project "$p" --compiler "$XUMI_COMPILER" --locked --cache target/logical-cache
python3 -m xumi_tools.project "$p" --compiler "$XUMI_COMPILER" --unit low --emit signature
python3 -m xumi_tools.resources "$p" --compiler "$XUMI_COMPILER" --synth all
python3 -m xumi_tools.timing "$p" --compiler "$XUMI_COMPILER" --target examples/stage10/xumi.toml --export-only --out target/logical-sdc
```

资源综合另需 Yosys。最后一行要求输出目录为空或尚不存在，仅导出 SDC，STA 状态为 `not_run`。工程报告顶层的 `bindings` 去重展示四条有效导入边，含源文件、行列、键、局部名、目标索引和声明名。单元的 `bindings` 相对该单元清单，另列 `instantiated` 与 `unused_members`。十一份 Xumi 输入包括七份实际展开的模块、三份索引和一份未实例化的 Spare。未实例化不保证模块体正确。

## 实测与复现

[输入和作用域](../experiments/logical_project/test_project.py)对应 `c37d1df`、`e97e8be`，[报告](../experiments/logical_project/test_reports.py)对应 `65e3aad`，[冷热程序](../experiments/logical_project/__main__.py)对应 `76221e2`。Linux x86-64、Python 3.14.4，Xumi 候选文件 SHA-256 为 `de6bf6ba02b08fd19013d68a423c994585e5146b51f27696ce9e9b74b8d7f92a`。使用 Yosys 0.52、Icarus 12.0、OpenSTA 2.0.17，`XUMI_LIBERTY` 指向[已固定的 SG13G2 三角库目录](stage-15.md)。下列五组分别通过 16、13、16、12、11 项，未跳过。未设置 `XUMI_LIBERTY` 会跳过模型联测。测量输出应使用新路径。

```sh
for suite in logical_project import_project stage14 resource_checks stage15; do
    python3 -m unittest discover -s "experiments/$suite" -t .
done
python3 -m experiments.logical_project --compiler "$XUMI_COMPILER" --rounds 20 --json target/logical-edits.json
```

[逐轮样本](../experiments/logical_project/results.json)保留 20 轮、每轮 13 步共 260 对请求。每轮从独立临时副本和空缓存开始，交替先测冷侧或带缓存侧。两边均调用 Python 构建 API，计入头部解析、复制、编译器进程、导出、六个显式事件检查和锁写入。冷侧不用持久缓存，带缓存侧保留本轮先前的成功快照。每步比较产物、签名、输入键、绑定与重放，失败时比较诊断。下表为 P50 / P95，单位 ms，取每组排序后第 10 和 19 项。同机并行运行其他任务，数值仅说明本次成本。

| 工程变化 | 缓存命中 / 重建 | 冷侧 | 带缓存侧 | 观察 |
| --- | --- | --- | --- | --- |
| 原样复编 | 3 / 0 | 53.520 / 72.057 | 37.318 / 58.277 | 三个单元可复用，仍校验依赖 |
| low 增加默认宽度参数 | 1 / 2 | 50.812 / 75.187 | 45.223 / 65.780 | low 的签名改变，顶层重查，high 命中 |
| 共享 Add 交换加数 | 0 / 3 | 40.606 / 69.092 | 41.692 / 82.534 | 签名未变，两个包和顶层都依赖这份实现 |
| 未实例化的 Spare 改为取反 | 0 / 3 | 47.021 / 60.536 | 47.220 / 65.147 | 传递输入改变，顶层全部产物和轨迹与原版相同 |
| 两包同时切换 basic.ops | 0 / 3 | 46.919 / 58.219 | 49.738 / 60.050 | 同名模块和签名，选择路径与行为改变 |
| 切回最初的算术实现 | 3 / 0 | 47.938 / 60.422 | 37.377 / 43.533 | 命中原快照，结果与干净构建相同 |

每轮十个成功步骤共 30 次单元查询，命中 16 次，重建 14 次，计入首次构建和三次撤销。另三步失败不计命中。低位包缺少 `basic.ops` 时报 `E_IMPORT`，只有一包切换时报 `E_LIBRARY`。两包都切到[替代实现](../experiments/logical_project/workspace/alternate/Add.xum)但保留原预期时，第 4 个事件首次发现 `sum` 期望 29、实际 30。替代实现先将右输入加一并保留低四位。按独立整数预期重放后通过，切回时恢复原测试。失败没有发布锁或新缓存项。当前按传递文件保守失效，全量重建时写缓存可能更慢。

两种入口的来源与预算一致，切换映射后旧锁和旧报告分别拒绝。原实现的 SV、Verilog-2001、字级和门级 RTLIL 通用综合均为 13 个触发器。按单上升沿、无复位、10 ns 和 [I/O 预算](../experiments/logical_project/workspace/io.xumt)，快、典型、慢角各核对 82/82 项，无建立或保持违例，重建同一份报告通过。这里只验证解释器行为、综合计数和映射后的时序，没有重做布线寄生、综合后行为与器件签核。

# 54a　逻辑库、扩展包和 HDL 文件的选择

**给 54b 的选择是一个逻辑名、一条目录规则、一次确定实现。** 源码继续用 `import common.math as M`。调用者只给库根目录，每个根只检查 `common/math.xum`。根是逻辑库的定位范围。扩展包则直接给包目录，只读其中的 `package.toml`。外部 RTL 的头文件路径属于包内工具配置。不给三者共用一个搜索列表。

这是[首轮目录试验](../stage-54paths.md)后的设计决定。实际入口见[源码根](../stage-54roots.md)和[工程扩展目录](../stage-54project.md)。下面的外部规则以链接中的文档、实现为依据，Xumi 列是本仓库的取舍。

## 为什么不照搬某一种语言

| 参考与已知行为 | Xumi 的选择 |
| --- | --- |
| [C/C++ 头文件](https://gcc.gnu.org/onlinedocs/gcc/Directory-Options.html)可按引号形式先查当前文件目录，再按参数顺序查找。[C++20 模块与 CMake](https://cmake.org/cmake/help/latest/manual/cmake-cxxmodules.7.html)则由编译器扫描依赖，让构建系统安排先后 | 使用声明头解析器提供依赖。只有显式相对文件引用从声明位置出发，逻辑名不先查旁边 |
| [Rust 的模块路径](https://doc.rust-lang.org/reference/items/modules.html)保留同名文件和目录内 `mod.rs` 两种布局，禁止二者同时提供同一模块。[Cargo 本地依赖](https://doc.rust-lang.org/cargo/reference/specifying-dependencies.html#specifying-path-dependencies)指向包含清单的具体目录 | 源码库只有一种推导路径。扩展包用固定清单，不再试探 `mod.xum`、`index.xum`、大小写变体或上级目录 |
| [Go 模块](https://go.dev/ref/mod#resolve-pkg-mod)按导入路径查包，构建列表中有多个模块提供同一包时拒绝。[Java 语言规范 §7.4.3](https://docs.oracle.com/javase/specs/jls/se21/html/jls-7.html#jls-7.4.3)要求从当前模块判断包是否唯一可见 | 每个包只看自己的显式依赖。不同路径的同键候选冲突，不能从父包借用未声明的库 |
| [Zig 0.15.2](https://ziglang.org/documentation/0.15.2/#Modules)按依赖模块名引用其入口。[Node.js 的 exports](https://nodejs.org/api/packages.html#package-entry-points)可限定公开子路径 | 名字、物理位置、导出集合分开。定位到 Xumi 索引后继续检查 `export` 与 `private`，同目录文件不会自动成为成员 |
| [Python 命名空间包](https://docs.python.org/3/reference/import.html#namespace-packages)允许多个位置组成同一包。[TypeScript rootDirs](https://www.typescriptlang.org/tsconfig/rootDirs.html)可将源目录与生成目录视为虚拟的共同根 | 允许生成目录提供不同的逻辑键。禁止拼接同键的成员，生成内容必须能追溯到明确输入与产物 |

## HDL 的额外约束

| 一手资料 | 具体影响 |
| --- | --- |
| [Veryl 本地依赖与属性](https://doc.veryl-lang.org/book/06_development_environment/02_dependencies.html)支持相对路径，属性覆盖限于直接依赖。[SV 文件集](https://doc.veryl-lang.org/book/06_development_environment/01_project_configuration/07_sv.html)分别列文件、包含目录与启用条件 | 同一库不同参数特化需分别保留身份。包内文件按声明清单定位。不能把 Xumi 库根原样传成 Verilog 包含目录 |
| [Spade](https://docs.spade-lang.org/namespaces.html)要求额外文件显式声明模块。[DSLX 导入](https://google.github.io/xls/dslx_reference/#imports)支持点分名与局部别名，其[加载实现](https://github.com/google/xls/blob/main/xls/dslx/import_routines.cc#L82-L165)还尝试工作目录、运行时资源目录及去掉首段的路径 | 保留点分名和局部别名。不得因为文件移动、输出目录或启动位置不同就去掉名称前缀重试 |
| [GHDL 手册](https://ghdl.github.io/ghdl/using/InvokingGHDL.html)提醒，增量重分析可能改变最近被分析的默认 architecture。[Verilator](https://verilator.org/guide/latest/verilating.html#finding-and-binding-modules)在显式配置和父库等规则后还可能按声明次序查找 | 选中的实现是构建输入。热构建、干净构建、不同读取顺序和重新生成后必须能核对相同的绑定 |
| [slang 参数](https://sv-lang.com/command-line-ref.html)把 `-I` 包含目录和 `-y` 模块库分开。容许库重定义的兼容开关保留首个定义。[FuseSoC](https://fusesoc.readthedocs.io/en/stable/user/package_manager/)遇到同一 VLNV 标识时后者替换前者 | 不借用 `-I` 表示 Xumi 库，不设置默认覆盖方向。同名歧义先在进入外部工具前解决 |
| [Chisel 外部模块](https://www.chisel-lang.org/docs/explanations/blackboxes)可另附仿真源。[Bender 的目标规则](https://pulp-platform.github.io/bender/targets.html)中，`verilator` 脚本默认启用 `synthesis`，`vsim` 启用 `simulation` | 工具名不足以决定任务。先选一个实现，按明确任务取其模型、综合文件和时序数据，三者可以是不同文件 |
| [FuseSoC 文件集](https://fusesoc.readthedocs.io/en/stable/user/build_system/core_files.html)保留文件顺序。[生成器缓存](https://fusesoc.readthedocs.io/en/stable/user/build_system/generators.html)需声明哪些参数引用文件才能追踪文件内容 | **根的次序不决定身份，已选实现内部的编译顺序仍然有意义。** 记录有序文件、宏、包含目录、生成器版本、参数、实际输入与输出摘要 |

## 在真实工具中交换库目录

[试验](../../experiments/stage54/views.py) `bf2126a` 使用默认 Rust 编译器从 [SampleTop](../../examples/stage9b/SampleTop.xum) 和 [SampleReg](../../examples/stage9b/SampleReg.xum) 输出 Verilog，拆出同名的两份寄存器定义。一份保留同步高复位优先，另一份故意把复位条件改成 `rst && enable`，模拟过期实现。两者有相同端口。测试台是 [9b 的 16 组独立对照](../../experiments/stage9b/register.sv)。

Icarus 12.0 用 `-y` 选择模块，以 `-Mmodule` 读取实际来源。Yosys 0.52 用 `hierarchy -libdir`，执行 `synth -noabc` 与结构检查，读取网表中的 `src`，再用 Icarus 单独重放综合网表。两个工具的路径顺序在每行保持相同。

| 两个工具各自收到的顺序 | 实际读取的实现 | RTL 仿真 | 综合网表回放 |
| --- | --- | ---: | ---: |
| 正确目录在前 | 正确 | 16/16 | 16/16 |
| 过期目录在前 | 过期 | 14/16 | 14/16 |
| 只给选定文件 | 正确 | 16/16 | 16/16 |

两次出错都在第 12、13 组，旧值为 1、复位为 1、使能为 0，数据分别是 0 和 1。实际保持 1，预期清零。错误的两份结果仍然彼此一致。仅比较仿真与综合结果会漏掉这个错误。仅给选定文件这条对照不覆盖厂商加密库等无法展开的情形。

[归档](../../experiments/stage54/views.json)含两份源码摘要、实际选择和失配组号。另有[纯 Xumi 的 256 组目录试验](../stage-54paths.md#仓库实测)，初次由实验脚本模拟目录选择，54f 增加了实际 CLI 的双根冲突与精确覆盖对照。两组分开计数。

```sh
cargo build --locked --release --bin xumi
out=$(mktemp)
python3 -m experiments.stage54.views --compiler target/release/xumi > "$out"
cmp experiments/stage54/views.json "$out"
```

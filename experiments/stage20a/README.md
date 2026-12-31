# 20a 导入写法对照的预登记

## 问题和材料

硬件定义和可见性不变，只改变如何在使用处指明外部模块、在工程边界绑定库路径。现有逐文件相对路径允许只传顶层编译，代价是搬动调用文件可能要更新其内部依赖。拟比较三种拼法，另列工具链实际交付的语法。三种拼法只借用表达思路，适配器仅处理下列样本里的单行导入与实例头，再转成第 19 阶段的文件导入。第三方语言和工具不参与运行。

- 固定旧编译器 SHA-256 为 `f163f4f81ec4898567095dcb112255d43b22291ce9fd4aa846a8453ff7ed13bb`。重建输入取第 19 阶段工程生成器与 `cf36f244` 的[项目归档](../stage19/projects.json)，按同一顺序重放 RoundRobinTx、Fft4、Fabric、BufferedRle、Conv 共 16,883 行。用 AudioMeter 加验两库同名 Channel、跨目录共享 Trial 和私有 Clip。只动临时副本。
- 原写法 `import Trial from "..."`。三个原型依次为 Rust 风格 `use common::math as Trial`、Zig 风格 `const Trial = @import("common.math")`、Veryl 风格从清单直接写 `common::math::XNarrow`。原生拟用 `import common.math as Trial`，另查末段短名与单段名。都用相同的键、声明与物理文件，相对路径基线无需额外绑定。
- 可读性按文件头能否枚举直接依赖、限定符在实例处是否完整衡量。报告改动行、依赖声明与限定用字节数，另计映射开销。观察键更名与文件搬动的修复位置。不据此声称真人阅读速度、编译速度或工程规模上限。
- 故意遗漏路径或键、重名、跨库访问私有成员。将 Clip 搬深一级，先查过期清单，再只修清单，必要时修 Clip 的内部路径。报告在哪一层失败及修复触点，不能把适配器报错误称编译器诊断。

## 接受顺序

1. 不允许静默绑定、跨库越权或改变电路。各原型必须重新解析其写出的文本，恢复与基线逐字节相同的输入。用真实工具比较四路硬件和解释器引脚。原生实现另查完整层次、来源和十处既有故障首差，重新在 Icarus、Yosys 跑五套工程四路综合前后，核对通用单元和触发器。仅来源路径或坐标变化可单列，不能删改电路内容。
2. 合格候选中优先保留文件局部显式依赖、别名消歧、移动后不必改内部逻辑，保留无需配置即可使用的文件形式。比较默认名的重复、改键传播与映射代价。若多种相当，保留已有关键词和实例拼法。不能由总字节最小单独决定选择。
3. 历史公开工程不计入盲测。缺少原生重放、真人试用或外部工具时相应结论留空。

## 原型完成后的原生检查补充

原生构建 `de6bf6ba` 把逻辑键用于产物中的定义名。例如 `Design$$` 变为 `board$Design$$`。先导出匹配输入的精确绑定表，按既有层次推导新名字，检查无碰撞、定义和实例图完全对应。保留原始输出摘要，再仅对上述前缀做一一逆映射，比较完整输出。另把共享 Trial 入口换至独立子目录，核对文件清单和来源注解的目录变化。旧文本判据继续独立适用于三个适配原型。

## 本地复查

从仓库根运行，需 Git 历史、Python 3.10+、Rust。全量另需 Icarus 与 Yosys。归档来自固定旧构建，另验从 `fe1fd44` 重新编译时二进制的 SHA-256 有差异。脚本记录实际摘要，仍逐项拒绝五个既有工程与原档的源码、输入、解释器引脚或四种输出差异。去掉 `--full` 只省略综合及其前后回放。输出写入新文件。

```sh
set -eu
mkdir -p target
work=$(mktemp -d "$PWD/target/import-check.XXXXXXXX")
mkdir "$work/old"
git archive fe1fd44 Cargo.toml Cargo.lock src build.rs examples | tar -x -C "$work/old"
cargo build --manifest-path "$work/old/Cargo.toml" --locked --release --bin xumi --target-dir "$work/base"
cargo build --locked --release --bin xumi --target-dir "$work/new"
old="$work/base/release/xumi"
python3 -m experiments.stage20a --old "$old" --json "$work/prototypes.json"
python3 -m experiments.stage20a --old "$old" --native "$work/new/release/xumi" --full --json "$work/native.json"
python3 -m unittest discover -s experiments/stage20a -t .
```

`prototypes.json` 和 `native.json` 各自的 `projects` 可与归档逐字段比较。前者只含历史语法和适配器，后者还核验新编译器直接接受原文件入口。两份报告中的 `expected` 都是旧构建实测，`raw` 为原生导入时的未改名输出，`synthesis` 使用同一批未经替换的输出。额外改键、搬移和恢复在新的临时目录重做检查，不重复计入样本数。

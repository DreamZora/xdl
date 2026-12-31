# 参数化有效位补验

[固定 N 的调用方对照](../README.md#有效位的附加对照)已有首轮结果。本轮在独立用户库 `checked.select` 中使用相同的逐位判断，参数改变时只重新展开普通 XDL。只改示例中的导入键，库仍按两个显式目录解析。以 RC2 包内 `std.coding` 提供数据或独热向量，两个入口模块仅将 valid 改接到私有的 [IndexValid](checked/IndexValid.xum)。解包目录保持原样，不注册新编译器能力。

对于正整数 N，K 为 `bits(N - 1)`，至少一位。低 i 位不超过常量上限低 i 位的条件记作 prior，从空位串为真开始。看更高的一位时，上限位为零要求地址位为零且 prior 成立，上限位为一则要求地址位为零或 prior 成立。每步只引入一个新的地址位。这些位可独立补全。常量的位选择在每次特化中确定，按位与、或对这个递推保留所有二态补全都能确定的结果。只需 K 步，选择器最多 4 步，译码器最多 6 步。组合逻辑始终零拍，新增层次与未使用的原 valid 的代价需单列检查。

## 批量复测之前的判据

1. 重用[原始 11 档](../results.json)，包括 460 行全已知输入和 10 档共 7,626 行的逐位对照。保留 (16,65) 的软件边界，不把 ORC 超宽拒绝计入通过。两个超宽配置都要求复现原诊断。程序、实例、参数、实际源码目录和各库摘要均须匹配。
2. 选择器补齐 N=1…16 的五位字，最高位置一并且低四位能唯一编码零起的字序。另给全零与全一输入。覆盖每个下标位的 0、1、X 全组合。译码器 N=1…64 全部逐个展开并穷举所有三值下标，复用原四档。这里的全形状指所有支持的路数，未穷举无限制的字宽或数据内容。
3. 静态解释器、适用的 ORC、双 RTL、字级与门级 RTLIL 综合前后均须匹配与首轮相同的独立预期。逐位复核 known 掩码，额外 X 和错误确定位均阻断这一试验。每种格式单列 Yosys 触发器、组合单元与路径级数。以已有直接写法和原始库的共同配置对照，记录任何代价增加。
4. 保留五个参数拒绝、两组字序及无效下标注错与恢复，附加缺失任一根目录和跨库私有成员拒绝。未进入标准库合同。若要迁入库体，另验语言特性组合、依赖锁迁移、调用工程与后续独立保留任务。

## 从仓库根复测

沿用[同版静态程序、ORC、Icarus 和 Yosys](../README.md#从仓库根复核)。离线检查会重算三值预期、读取原版、参数化版及对偶版各自的归档，核对全部路数、原来出现过的代价回退与合成后结果。实际复测在独立临时目录中重建。以下命令默认单任务，适当时另加 `--jobs 4`。为避免干扰性能复测，功能验证另择时段。

```sh
set -eu
python3 -m unittest discover -s experiments/stage80select -t .
build=target/p83build/one
set -- --compiler "$build/dist/kit/xdl" --orc "$build/jit/release/xdl"
python3 -m experiments.stage80select.parameterized "$@" --out target/select-pair.json.gz
python3 -m experiments.stage80select.parameterized "$@" --dual --out target/select-dual.json.gz
python3 - <<'PY'
import gzip, json
from pathlib import Path
root = Path("experiments/stage80select/library")
for kind, folder in (("pair", root), ("dual", root/"dual")):
    with gzip.open(folder/"results.json.gz") as saved, gzip.open(f"target/select-{kind}.json.gz") as new:
        assert json.load(saved) == json.load(new)
PY
```

首条实跑命令重建原库和[正向比较](checked/IndexValid.xum)，将两套结果并列。第二条实跑命令用原归档作为参照，仅在新目录副本中替换[对偶比较](dual/IndexValid.xum)。三组的硬件样本、刺激和前后结果分别存放。不同临时目录下的缺根错误只归一化显式根路径。首次对照的 `missing-user` 消息含本地绝对路径，补上归一化后重新执行，除该路径外所有数据不变。

调用时仅将 `import std.coding as C` 换成 `import checked.select as C`，另给 `--library-root experiments/stage80select/library` 与 `--library-root "$build/dist/kit/stdlib"`。这会选中首次参数化版本。若要单独试用对偶版本，复制 `library/checked/` 到临时根下的 `checked/`，用 `library/dual/IndexValid.xdl` 替换副本中的同名私有模块。第一个 `--library-root` 只给这个临时根。两种实现都保留 RC2 的原库。

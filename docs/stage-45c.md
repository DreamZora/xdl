# 45c　现代 HDL 能力基线与 XDL 缺口

**优先解决三类仍需手工维护的关系。** 一份静态描述能否稳定生成一组电路，一组连接能否保留字段、方向与时钟身份，一条数值表达式能否看出宽度、符号和边界行为。能用现有语言稳定表达、核对的算法和结构先进入库。通用检查、生成与调试先由工具承担。是否引入新语言机制要用显式写法作对照。

## 可核对的外部能力

2026-12-27 复查[相近项目](related-projects.md)和[专题研究](studies/README.md)的上游文档、发布记录与回归用例。独立 RTL 语言选 Veryl、Spade、Arch。DSLX 仅用于数值与验证语义对照，不把 XLS 自动排程当作显式 RTL 时序。下表记录能找到公开接口或测试的能力，没有运行外部编译器或比较速度。Veryl 与 Spade 的在线手册可能跟随开发分支变化。版本对照见 [Veryl v0.23.0](https://github.com/veryl-lang/veryl/releases/tag/v0.23.0) 和 [Arch v0.74.2](https://github.com/arch-hdl-lang/arch-com/releases/tag/v0.74.2)。

| 能力 | 实际提供的机制 | 适用于 XDL 的判据 |
| --- | --- | --- |
| 参数和静态生成 | Veryl 的 [generate](https://doc.veryl-lang.org/book/05_language_reference/06_declaration/09_generate.html) 用具名范围和条件生成声明。Spade 用 [gen if](https://docs.spade-lang.org/metaprogramming.html) 只展开选中的分支，可以配合递归处理数组。Arch 的 [where 回归](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/tests/param_where_constraints.rs) 对照默认值、调用实参和单独编译 | 区分展开条件和硬件选择。给每个展开对象保留源位置、索引、参数和调用实例。失败在错误调用点复现 |
| 数据与端口 | Spade 分别描述[结构体](https://docs.spade-lang.org/types.html)、[枚举和模式匹配](https://docs.spade-lang.org/enums.html)及[逆向信号](https://docs.spade-lang.org/wires.html)。Veryl 的 [interface 和 modport](https://doc.veryl-lang.org/book/05_language_reference/08_interface.html) 按角色定义成组端口 | 分开定义数值的位布局和连线的方向。既查字段宽度，也查方向、端点归属和扁平化后的实际网 |
| 数值 | [DSLX 位运算与移位](https://google.github.io/xls/dslx_reference/#shift-expressions)允许无符号移位量与左操作数不同宽，右移填充由左操作数的符号性决定。[算术结果](https://google.github.io/xls/dslx_reference/#binary-expressions)与操作数同型，要保留额外位时显式扩宽 | 保留 XDL 回绕和扩位的区分。独立约定超宽移位、符号扩展及乘法结果的宽度，避免把某个工程的截位策略设为默认 |
| 复用 | Veryl [泛型](https://doc.veryl-lang.org/book/05_language_reference/14_generics.html)覆盖函数、模块和接口。[标准库](https://doc.veryl-lang.org/book/05_language_reference/16_standard_library.html)有专属名字空间。Spade 的 [Swim 依赖](https://docs.spade-lang.org/libraries.html)支持本地路径及固定 Git 修订 | 先查普通 XDL 模块是否足够。相同特化可共享定义，独立状态和依赖身份不能合并。标准库和自定义库应通过同一套规则使用 |
| 时序与有效性 | Spade 的[流水线](https://docs.spade-lang.org/pipelines_hw.html)能诊断值尚需几级才可用。Veryl 有[时钟域标注](https://doc.veryl-lang.org/book/05_language_reference/15_clock_domain_annotation.html)。Arch 公开了[时钟和复位域检查及历史互相遮蔽的反例](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/doc/cdc-rdc-evidence.md) | 延迟、启动间隔、受阻时的保持和真正交付需要分别观察。复位域豁免不能同时屏蔽跨时钟错误。域检查不能给出器件裕量 |
| 验证与调试 | Veryl 的[集成测试](https://doc.veryl-lang.org/book/05_language_reference/13_integrated_test.html)区分本机、SV 和 cocotb。Spade 的[测试](https://docs.spade-lang.org/simulation.html)能结合 cocotb 和波形。Arch 的[使用说明](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/README.md)列出自动断言。[DSLX QuickCheck](https://google.github.io/xls/dslx_reference/#quickcheck)可从属性生成输入 | 对照触发次数、采样相位、反例、可达性和实际引擎。明确区分随机测试、有限帧证明与不受帧数限制的证明 |
| 编辑和互操作 | Veryl 提供[语言服务器](https://doc.veryl-lang.org/book/06_development_environment/08_language_server.html)并支持[引用外部 SV 名字](https://doc.veryl-lang.org/book/05_language_reference/10_systemverilog_interoperation.html)。后者的可解析性取决于下游实现 | 编辑器和批处理必须解析到同一符号和源码区间。外部 IP 要核对参数、引脚、可执行模型与任务类型。保留无法核实的配置 |

## 15 个可执行的语法探针

冻结 [Rust 前端](../src/syntax/parser.rs)与[表达式检查器](../src/elab/expr.rs)在 `abea642` 的状态。在这个修订中，`local-types` 已进入 [Cargo 默认特性](../Cargo.toml)，旧入口 `--no-default-features` 保留。这里只说明编译器行为，采纳依据另查 [45a](stage-45a.md)、[独立修改](stage-45ai.md)和[保留工程](../experiments/stage45hold/README.md)。

在 Linux x86-64、Rust 1.99、Python 3.14 上分别重建，两套程序的 SHA-256 前缀为 `947184e7` 和 `bee3e368`。两侧各 15 项符合预期，旧构建 3 个合法、12 个拒绝，默认 4 个合法、11 个拒绝。唯一预期差异是局部标注。旧版拒绝被正确复现不等于相应特性可用。下方只验语法、展开和 IR 导出，硬件行为要靠后面的工程验证。

从完整 Git 仓库根运行。使用历史源码独立目录，保留现有构建。修改语言后，先保存原拒绝，再把新的肯定用例和原错误案例分开登记，不把任意非零退出计作通过。

```sh
set -eu
mkdir -p target
w=$(mktemp -d "$PWD/target/features45.XXXXXXXX")
git archive abea642 Cargo.toml Cargo.lock build.rs src examples stdlib | tar -x -C "$w"
cargo build -j 2 --locked --release --bin xdl --manifest-path "$w/Cargo.toml" --no-default-features
cp "$w/target/release/xdl" "$w/base"
cargo build -j 2 --locked --release --bin xdl --manifest-path "$w/Cargo.toml"
cp "$w/target/release/xdl" "$w/local"
python3 - "$w/base" "$w/local" <<'PY'
import json, re, subprocess, sys, tempfile
from pathlib import Path
cases = {
    "x +% 1": "ok",
    "(bit_at(n, 0) ? 1 : 0) ? x : 0": "ok",
    "slice(cat(x, n), 7, 0)": "ok",
    "slice(x, 8, 1)": "E_RANGE",
    "x +& x": "E_TYPE",
    "x * x": "E_CONST",
    "x >> n": "E_SYNTAX",
    "bit_at(x, n) ? x : 0": "E_CONST",
    "f(x)": "E_CALL",
    "x +% 256": "E_RANGE",
}
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)/"P.xdl"
    for program, typed in zip(sys.argv[1:], ("E_SYNTAX", "ok"), strict=True):
        inputs = "module P[W: pos = 8](in x:uint[W], in n:uint[3], out y:uint[W])"
        def check(body, want, head=inputs):
            path.write_text(head+" { "+body+" }\n")
            result = subprocess.run([program, path, "--emit", "ir"], text=True, capture_output=True)
            if not result.returncode:
                json.loads(result.stdout)
                got = "ok"
            else:
                got = re.search(r"\bE_[A-Z_]+\b", result.stderr)[0]
            if (result.returncode, got) != (int(want != "ok"), want):
                raise SystemExit((program, body, want, result.stderr))
        for expr, want in cases.items():
            check("drive y = "+expr, want)
        check("let a:uint[W] = x drive y = a", typed)
        check("drive y = x", "E_SYNTAX", inputs.replace("uint[W]", "sint[W]"))
        check("drive y = x", "E_SYNTAX", inputs.replace("uint[W]", "Pair"))
        check("for i in 0..W { drive y = x }", "E_SYNTAX")
        check("drive y = x", "E_CONSTRAINT", inputs+" where W <= 7")
        print(Path(program).name, "15/15")
PY
```

**三个容易误读的结果。** `x * x` 的 `E_CONST` 表示星号在展开期可以乘自然数，这里却传入硬件信号。不能将乘法工程的成功当作数据通路已有乘法操作。`bit_at(x, n)` 的 `n` 是硬件值，静态取位拒绝它。运行期选一项应另核对无效编码和多路选择器代价。`Pair` 和 `f` 两个探针只测具体写法。没有用户定义类型和函数的判断还要检查该修订的模块、类型、绑定声明和内建调用规则。

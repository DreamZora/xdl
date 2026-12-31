# 44b　嵌套条件与展开期自然数

**修复了一类合法表达式被拒绝的问题，以及一类把展开错误归因于时钟域的诊断。** 规则沿用[现有语法](syntax.md#首轮三种方案的公共语法)。没有引入新字面量、隐式截断或运行期参数。最小输入和首次失败见[复现记录](../experiments/stage44b/README.md)。

## 条件端口本身就有类型

```xumi
module Condition(in s:bit, out q:uint[3]) {
    drive q = (s ? 1 : 0) ? 7 : 2
}
```

原版在第一个 `?` 报 `E_TYPE`。外层选择的条件位置要求 `bit`，展开器却只把结果类型传给数据分支。[修复 e6ef1ca](../src/elab/expr.rs) 让内层选择收到条件输入的 `bit` 类型。外层两支仍按 `uint[3]` 检查。把内层的 1 改成 2 现在直接指向这个越界常量并报 `E_RANGE`。

- 条件可以继续嵌套。`uint[1]` 不会自动转换为 `bit`。比较或算术的两个无类型操作数仍不能依赖结果反推位宽。
- [独立测试台](../experiments/stage44b/check.sv)在 SV、Verilog-2001、字级 RTLIL 和直接门级下分别检查 4 个输入。`s=0` 得到 `010`，`s=1` 得到 `111`，`s=X/Z` 均得到 `x1x`。两份 RTLIL 仅用 Yosys 转成 Verilog 供 Icarus 仿真。未知输入是该电路的数字仿真观察值。

## 展开期与数据通路

原展开器先按硬件规则构图，再要求结果为自然数。父模块的实例实参在进入同步块前计算，导致块内的参数 `W = 1 + n` 会误报从域外读取同域输入。宽度表达式用到异域信号时还会引出虚假的跨域错误。

[修复 a5ca763](../src/elab/expr.rs) 只读求值非负整数、常量名、加减乘、`bits` 和 `exact_div`。展开期禁止使用的已知硬件输入报 `E_CONST`。[实例绑定](../src/elab/instances.rs)保留内部失败词元、参数名和调用路径。真实的数据连接继续检查时钟域。未知标识符、错误函数参数个数、非精确除法、负值和零参数仍拒绝。`where` 检查仍报告 `E_CONSTRAINT` 并显示已代入的数值。

[五项 Rust 回归](../tests/elab_regressions.rs)覆盖上述正反例、实例失败后复用最后成功快照，以及从参数默认值、约束到硬件输出的整数精度。取 `N=1、2、3、2^129、2^129+1`，`bits(N-1)` 依次为 1、1、2、129、130，输出为 `N-1`，IR 各只有一个常量节点。

## 从仓库根复测

Linux 上使用 Rust 1.99.0、Python 3.14.4、Yosys 0.52 与 Icarus 12.0。默认全目标 369 项通过，10 项默认忽略。并行的 44a 修复 `b57f60e` 后重跑局部类型配置，以下 8 个测试目标合计 47 项通过。两种配置的 Clippy 均通过。Python 两项均运行。额外双 RTL 回放每种格式 36 组共 3,746 个向量，另有 190 个嵌套样本和综合前后各 38 个拼接样本。

```sh
export CARGO_TARGET_DIR="$PWD/target/p44b"
cargo test --locked --all-targets
cargo test --locked --features experimental-local-types \
    --test elab_regressions --test local_types --test project_binding --test error_context \
    --test adder --test clock_front --test storage_front --test channel_front
cargo clippy --locked --all-targets -- -D warnings
cargo clippy --locked --all-targets --features experimental-local-types -- -D warnings
cargo build --locked --release --bin xumi
export XUMI_COMPILER="$CARGO_TARGET_DIR/release/xumi"
python3 -m unittest discover -s experiments/stage44b -t .
python3 -m experiments.stage5.check_extra --compiler "$XUMI_COMPILER"
```

[原始产物对照](../experiments/stage44b/compare.py)比较 36 组已有设计、三种深度的 RAM 和一份三层工程。IR、签名、网表映射与四种输出共 280 份逐字节一致。基线使用修复前的 `2298f53`，候选含 44a 和 44c 的前端改动。此项只核对这些输入上的产物，不衡量性能。

```sh
old=$(mktemp -d "$CARGO_TARGET_DIR/source.XXXXXXXX")
git archive 2298f53 Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$old"
cargo build --locked --release --bin xdl --manifest-path "$old/Cargo.toml" \
    --target-dir "$CARGO_TARGET_DIR/old"
python3 -m experiments.stage44b.compare --baseline "$CARGO_TARGET_DIR/old/release/xdl" \
    --compiler "$XUMI_COMPILER"
```

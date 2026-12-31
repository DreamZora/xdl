# 50a、50b　通用定宽全积候选的硬件验收

[46h](../stage46h/README.md) 的标准库能表达两种全积，但展开的加法树能否保留目标乘法单元是另一个问题。预登记本轮不改标准库。以 `e4f01ce` 的隔离位操作构建 `ddbbd09c` 和 [普通乘法库](https://github.com/DreamZora/xumi/blob/e003526f4f0675336d97536fa7c2f56a2c6cc8bd27c949dec72cc7433100566e/stdlib/std/product.xdl) 为原版，保留原程序拒绝新写法的证据。46h 的原库、应用、器件测试台及两份报告统一取自 `e003526f`，候选电路取自本目录。

- `umul(x,y)`、`smul(x,y)` 两输入分别为独立宽度 A、B 的硬件 uint，前者按无符号、后者按各自补码解释。两者都返回完整 A+B 位的 uint。编译期乘法保持原定义。禁止按顶层名称或库标识做推断。
- 最小例复用 [46h 的数学预期](../stage46h/__init__.py)。1 至 5 位所有有序组合穷举，另测 8、17、32、64、65 位及非对称宽度，再测 66 位第二操作数超出库限制时的行为。采样边界、负数、交错位、宽度溢出、位宽相同但符号出错。另将积直接放入拼接、比较和另一次乘法，防止 RTL 外层表达式改变位宽或符号。
- 两类应用分别保持 [Fir5](https://github.com/DreamZora/xumi/blob/e003526f4f0675336d97536fa7c2f56a2c6cc8bd27c949dec72cc7433100566e/examples/stage46h/Fir5.xdl) 的系数、抽头、清空及舍入，和一拍线性地址计算的行号、跨行间隔、偏移量、标记、反压与取消。以跨拍独立模型检查接受与交付。按首次差异捕获错误符号和控制。记录源例、产物、输入、状态、通用单元与最长组合级数。
- 解释器和显式 ORC 分别验收。ORC 遇超宽只记为拒绝。SV、Verilog、字级和门级 RTLIL 综合前后都要检查。全已知位对照不推断四态传播。实际寄存器与单元代价逐项比较。若工具超限或综合更贵，单列实际差异。
- 固定 8×8 双变量、完整 16 位输出，在 UltraPlus 目标逐份检查四种输出启用及禁用 DSP 后的原语和输入形状。用同版 Yosys 的 `cells_sim.v` 对映射后 Verilog 穷举 65,536 对输入。对比 [46h 的库和 Verilog 基线](../stage46h/device.json)。无注册级，不能由综合推断部署时钟、物理时序或实板表现。

## 从仓库根复测

需 Python 3.11+、Rust、Git、LLVM 21、Yosys 0.52 含 iCE40 模型、Icarus 12.0。为复现原始程序，分别构建 48a 映射修复版、冻结位操作 ORC、全积候选和分层压缩版。保留 `PATH` 中的工具及 `LLVM_CONFIG` 设置，在当前仓库根运行以下脚本。

```sh
work=$(mktemp -d)
for rev in e4f01ce 5f66564 051bcaa 26dc4db; do
    mkdir -p "$work/$rev"
    git archive "$rev" Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$work/$rev"
done
build_xumi() {
    (cd "$work/$1" && cargo build --locked --release --bin xumi --target-dir "$work/$2" --features "$3")
}
build_xumi e4f01ce old experimental-word-ops
build_xumi 5f66564 oldjit experimental-word-ops,llvm-orc
build_xumi 051bcaa new experimental-product
build_xumi 051bcaa jit experimental-product,llvm-orc
exe="$work/new/release/xumi"
jit="$work/jit/release/xumi"
python3 -m experiments.stage50hw.baseline --compiler "$work/old/release/xumi" \
    --orc "$work/oldjit/release/xumi" --jobs 4 --compare
python3 -m experiments.stage50hw --compiler "$exe" --orc "$jit" --jobs 6 --compare
python3 -m experiments.stage50hw.device --compiler "$exe" --jobs 5 --compare
# 默认为全积和位操作，另核对分层压缩后的直接门级输出。
build_xumi 26dc4db opt ""
build_xumi 26dc4db optjit llvm-orc
exe="$work/opt/release/xumi"
jit="$work/optjit/release/xumi"
python3 -m experiments.stage50hw --compiler "$exe" --orc "$jit" --jobs 6 --compare --optimized
python3 -m experiments.stage50hw.device --compiler "$exe" --jobs 5 --compare --optimized
python3 -m unittest discover -s experiments/stage50hw -t .
```

`baseline` 复查原程序拒绝和原库产物。`--compare` 会比较程序摘要，需同版工具链和构建条件。主程序及 `device` 分别以 `--compare` 对照 `051bcaa`，以 `--compare --optimized` 对照 `26dc4db`。用其他程序复测时允许编译器摘要不同，其余结果须一致。主程序的 `--quick --compare` 跳过综合和 Icarus，仍逐一检查 45 项双引擎预期、来源映射、输出摘要与原库兼容性。各入口可加 `--json path` 输出新报告，已存在的文件会被拒绝。`device` 默认从 Yosys 所在安装目录查找模型，也可用 `--model path` 指定与 46h 摘要相同的文件。

见[实测与失败边界](../../docs/stage-50hw.md)。

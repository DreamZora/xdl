# 补码运算的三条实现路径

## 冻结前的公开判据

基线取 `cedfa971`。第 91 阶段 [WordOps](../../stage91/types/WordOps.xum) 中 `a=7,b=1,W=3` 的 `smul` 输出 31，按原类型大于零。要求旧源码及原始位型输入保持这一结果。对需要补码语义的新调用者，分别用显式位运算、普通 Xumi 模块和隔离的 Rust 类型探针实现。所有输入输出按原始位串传输。

- 小控制器用两个同宽补码量作上下界比较，另与两位数相乘，比较全积和零。采用整数真值表，查负极值、一位、极性翻转、负积换正及符号穿过模块端口。每个输入检查宽加、回绕、移位、符号扩展和截断。穷举 1、3 位输入，17、65、129 位取边界。对符号位与其他位未知的短输入，检查是否产生错误的确定位。
- [第 94 阶段](../../stage94/README.md)的两档乘加复用独立刺激和预期。保留停顿、无效数据、复位与有效位。分别注入零扩展和错拍。另用无停顿组合算例检验现有 `round_even`、`narrow` 的半值取偶和饱和策略，防止把定点缩放隐式并入类型。
- 对已知输入逐项检查解释执行、Verilog 和 SystemVerilog 直接执行、两种 RTL 和两级 RTLIL 的综合后回放。按同一 Yosys 脚本列出组合和时序单元。对正例、混合运算、端口、超界常量和宽度错误核对主诊断。变更后重验旧工程和恢复。含未知位只对声明的路径给结论。

## 探针边界

`sint[W]` 表示 W 位补码。常量在类型已知处检查数值范围。混合符号不自动扩展，`as_uint(x)` 和 `as_sint(x)` 仅重解同宽位型。原有 `smul(uint, uint)` 仍返回无符号位型，两个 `sint` 操作数的全积返回有符号结果。比较按类型决定顺序，`+&` 有符号结果多一位；`+%`、`-%`、`sar` 保持类型。`slice`、`cat` 返回 `uint`。存储器仍以无符号位型写入和读出。

另有[独立任务](hold/registration.md)和[配对修改](edit/README.md)。在候选冻结后揭题。仅通过公开测试不作为正式采纳的依据。

## 复测

[第 95 阶段结论及逐项结果](../../../docs/stage-95-signed.md)区分当前可用的位型写法、冻结探针和修订版。以下从仓库根执行。普通工程不需要 Python 或试验编译器。

```sh
cargo build --locked --release --bin xumi
d=experiments/stage95/signed
target/release/xumi "$d/plain/Control.xum" --lib "$d/plain/multiply.xum" --sim - <<'INPUT'
{"inputs":{"value":7,"limit":1,"gain":1,"shift":2},"expect":{"below":1,"above":0,"last_negative":1,"product":31,"sum":0,"wrapped":0,"asr":7,"clipped_bits":7}}
INPUT
target/release/xumi "$d/library/Control.xum" --lib "$d/plain/multiply.xum" \
    --library-root stdlib --library-root experiments/stage97/components/lib --emit sv
```

使用 Git 完整历史、Rust 1.99、已缓存的 Cargo 依赖、GNU patch、Python 3.10+、Icarus 12 和 Yosys 0.52。首次安装见[编译器对照](../../stage94/xumi/README.md)。本机可先 `source target/p38/env.sh`。旧探针只识别原库索引。逐字节复核旧报告时，请先单独检出 `7eaade15`，从该修订的本页运行历史脚本及其原始 `.xdl` 输入；开发版用上面的 `.xum` 调用。重放保留原修订，`728c782b` 和 `cedfa971` 的 Rust 编译代码相同。标准根为当前小写命名版，实验比较器见 [trial.math](../../stage97/components/lib/trial/math.xum)。

```sh
set -e
d=experiments/stage95/signed
bash experiments/stage94/xumi/setup.sh
bash "$d/build.sh"
python3 -m experiments.stage95.signed.check
python3 -m experiments.stage95.signed.faults
python3 -m experiments.stage95.signed.cost
python3 -m experiments.stage95.signed.hold
bash "$d/tools.sh"
bash "$d/review/build.sh"
python3 -m experiments.stage95.signed.review
python3 -m experiments.stage95.signed.review.storage
```

`check`、`faults`、`cost`、`review` 默认核对[原始报告](../../../docs/measurements/stage-95/signed/)。要单独记录本轮结果，可在对应命令后加 `--record 新文件路径`，每份报告使用不同路径。

[独立修改与评分](edit/README.md#隐藏判据与复核)另行运行。两份试验二进制分别在 `target/stage95signed/probe/target/release/xdl`（冻结版，只用于复现）和 `target/stage95signed/revised/target/release/xdl`（修订版）。检查有符号工程用修订版及其同目录树中的配套工具，不能将有符号 IR 当成旧工具的 v1 输入。以下用修订版核对四位和的界限，另跑相关 Rust 测试。148 项中包括需显式开启的外部端口检查。

```sh
s=target/stage95signed/revised
d=experiments/stage95/signed/typed
"$s/target/release/xdl" "$d/Control.xum" --lib "$d/multiply.xum" --emit ir | \
    (cd "$s" && python3 -m xdl_tools.ranges - sum)
(cd "$s" && cargo test --offline --locked --lib --test full_product --test named_data \
    --test pure_functions --test native_interfaces --test static_generate --test word_ops \
    --test io_budget --test timing_hierarchy --test timing --test native_composition \
    --test session_v1 --test port_widths -- --include-ignored)
```

另选 LLVM 21 与 Linux x86-64，在冻结版验证 ORC：

```sh
(cd target/stage95signed/probe && cargo build --locked --release --offline \
    --features llvm-orc --bin xdl --target-dir ../jit)
python3 -m experiments.stage95.signed.orc
```

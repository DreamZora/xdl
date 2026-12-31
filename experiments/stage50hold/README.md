# 50c　全积语法的独立保留任务

预登记一项仓储盘点与交付记账工程。按[四轮验证第三轮](../../docs/circuit-validation.md#四轮验证与收录条件)，由未参与候选实现的执行者保留合同、激励、逐拍预期和注错判据，在候选修订冻结后公开。记录真实首次迁移和修复过程。

同时使用无符号与补码全积，独立核对状态、停顿、取消、复位和账面变动。相同输入下比较普通 Xumi 与候选表达式。复核解释器、ORC、双 RTL 和两级网表综合前后结果与硬件代价，拒绝与未覆盖项另列。若需改变候选语义，本次任务计失败，后续只作回归。

用 GNU sha256sum 按文件名顺序对 contract.md、oracle.py 生成清单 SHA256SUMS。清单的 SHA-256 为 `444bff68d0171240749f4c953ab2a7acf1585cf260657d10b138a51e18700d91`。

## 追加的编辑测量

在原合同、判据与首稿已经公开后追加一项工程测量。固定最大参数，使用同一解释器程序，分别用两份相同库写法估计进程与系统波动，再和迁移写法比较。每次交错顺序先保存错误文件，再原样修复。错误样本是已披露的第二拍符号故障。计时从写文件开始，分别至收到实际诊断、修复后读到第一对非空账单及核对完成、完整运行并核对结束。每次新进程，缓存不清空，未测常驻会话。各 101 组，归档原始时间，比较中位数和 P95。这项不改变语言判据，不单独推断仿真内核、所有工程或人类编辑的效率。

## 复测

[报告](../../docs/stage-50hold.md)记录首试、计数、硬件代价与编辑样本。解封后只作回归。需要完整 Git 历史、Python 3.11+、Rust 1.99、LLVM 21、Yosys 0.52 与 Icarus 12。初次测量的两套编译器用下列修订重新构建。从当前仓库根运行测试，不替换当前源码。

```sh
python3 -m unittest discover -s experiments/stage50hold -t .
work=$(mktemp -d)
for rev in edc4926 051bcaa; do
    git clone -q --local . "$work/$rev"
    git -C "$work/$rev" checkout -q --detach "$rev"
done
(cd "$work/edc4926" && cargo build --release --locked --bin xumi --target-dir "$work/old")
(cd "$work/051bcaa" && cargo build --release --locked --bin xumi --target-dir "$work/product" --features experimental-product)
(cd "$work/051bcaa" && cargo build --release --locked --bin xumi --target-dir "$work/orc" --features experimental-product,llvm-orc)
exe="$work/product/release/xumi"
jit="$work/orc/release/xumi"
(cd experiments/stage50hold && sha256sum -c SHA256SUMS)
python3 -m experiments.stage50hold.legacy --baseline "$work/old/release/xumi" --out "$work/legacy.json" --compare
python3 -m experiments.stage50hold --compiler "$exe" --jit "$jit" --out "$work/quick.json" --quick
python3 -m experiments.stage50hold --compiler "$exe" --jit "$jit" --out "$work/full.json" --jobs 4 --compare
python3 -m experiments.stage50hold.measure --compiler "$exe" --out "$work/time.json"
```

`--out` 必须指向未占用的文件。`legacy --compare` 包括原程序的 SHA-256；换工具链需去掉此项并单独查验差异。候选的 `--compare` 单独列出编译器摘要差异，要求其余来源、首差、工具版本、产物和成本相同。对新改版的目标程序先去掉 `--compare` 独立生成报告。快速运行只做双引擎、完整输入和故障，不生成硬件报告。重测时间保留原始纳秒数，按各轮第一项所列顺序读取三组数据，每组依次为错误进程结束、修复后三拍通过、修复后完整核验。

## 51 直接门级复查

保留 `051bcaa` 首试和原始全部数据。用 `26dc4db` 重新执行相同 70 组完整测试，逐项比较激励、状态、故障位置、解释器、ORC、四种输出和映射。在此前已公开的保留工程上只做回归。预期普通库全部结果不变，原生写法只允许直接门级和相应来源映射发生变化。记录各档位宽下的组合单元、级数、状态位与文件大小差异，单列退化。另对照 iCE40 的映射资源和可执行数字模型。

接上面的 `work` 和 `exe` 运行。保留 `051bcaa` 的 `experimental-product` 作为旧原生编译器。新版使用默认构建和单独启用的 `llvm-orc`。新版输出用 [gates](gates.py) 对比，原来的顶层 `--compare` 仍以第一次实现为准。

```sh
git clone -q --local . "$work/51"
git -C "$work/51" checkout -q --detach 26dc4db
(cd "$work/51" && cargo build --release --locked --bin xumi --target-dir "$work/new")
(cd "$work/51" && cargo build --release --locked --bin xumi --target-dir "$work/new-orc" --features llvm-orc)
new="$work/new/release/xumi"
python3 -m experiments.stage50hold --compiler "$new" --jit "$work/new-orc/release/xumi" --jobs 6 --out "$work/51.json"
python3 -m experiments.stage50hold.gates "$work/51.json" --compare
python3 -m experiments.stage50hold.chip --old "$exe" --compiler "$new" --jobs 5 --out "$work/chip.json" --compare
```

映射回放默认从 Yosys 所在前缀下的 `share/yosys/ice40/cells_sim.v` 查找模型，也可用 `--model` 指定同版文件。复测时两程序的摘要可单列差异，激励、工具、模型和所有实际映射须一致。[阶段 51 结果](../../docs/stage-50hold.md#51-新门级复核)列出各档变化。

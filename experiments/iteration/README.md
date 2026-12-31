# 第 104 至 112 阶段的独立验证约定

开发基线 `b9e43c1a`，默认 release。按[路线图](../../docs/roadmap.md#第-104-至-112-阶段)和[四轮条件](../../docs/circuit-validation.md#四轮验证与收录条件)执行。旧工程和已公开的修改只作回归。

| 任务 | 与公开工程分开的保留场景 | 判据摘要 |
| --- | --- | --- |
| 104 | 双向流量核算，带历史状态的带符号修正与阈值输出 | 用整数参考查最小负数、两种相反方向、符号跨端口和保持。对照旧位型写法，混用类型应定位 |
| 105、106、107 | 多席位排班，记录载荷的分组与交接 | 查非方阵编号、同宽异义字段、局部替换、合法改接与非法下标，位置和有效位分别核对 |
| 108 | 两个独立消费者接收同一条校准记录 | 按每端实际交付判定背压、复位、重复和取消，不得仅对照末值 |
| 109 | 有等待的预约，检查未发生和发生后逾期 | 同一输入在监测与形式反例中定位首次故障，分清假设和结论 |
| 110 | 循环位置读出与分区报警 | 分开核对码字变换、反向解码及边界，避免编解码互相抵消错误 |
| 111、112 | 设备日志采样与刷新 | 按可见提交检查回放、启动、停顿、末次写；计时、仿真结果和物理证据分列 |

任务和判据摘要在候选冻结前登记。独立会话隔离详细激励、注错点与答案，不向设计者提前公开。详细文件保存与候选提交的先后见[排班台](../../docs/stage-105-107-hold.md)和[位置报警](../stage110hold/README.md)。只有拟正式收录的语义与模块在通过公开试验后进入独立迁移。对照题和候选题使用相同的公开任务、文档权限、编译工具和预算，分别交给未参与设计的新会话。固定默认模型设置，交错分配，首稿后最多两次公开反馈修正，限时每份 15 分钟。隐藏输入只用于评分。记录首稿、首错、修复、修改范围、用时与未通过项；不可观察的 token 与模型修订记为未测。交卷后核对独立预期、硬件代价与恢复。一次作答不外推总体效率。

## 同一程序的合并验收

使用当前开发版的默认 release 及[正式库](../../stdlib/README.md)，从仓库根执行。四语言联合回放需要[第 94 阶段的离线依赖](../stage94/README.md#复测完整矩阵)和新的输出目录。三类整机的固定上游与输入见[独立入口](systems/README.md)。

```sh
set -eu
cargo build --locked --release --bin xumi
compiler=target/release/xumi
python3 -m experiments.stage94 target/iteration/matrix --compiler "$compiler"
python3 -m experiments.stage94.review target/iteration/matrix/report.json
"$compiler" catalog check --std --library-root stdlib
python3 -m experiments.iteration.standalone "$compiler" >target/iteration/standalone.json
cmp experiments/iteration/standalone.json target/iteration/standalone.json
```

[隔离测试](standalone.py)在 Linux x86-64 使用 bubblewrap。只挂载实际可执行文件、动态加载器和三份系统库、明确传入的标准库及 14 个调用工程和向量。命名空间没有 Python、源码仓库、网络或外部 EDA。每个工程均先验证缺根拒绝，再核对导入、实例、引脚、源码映射、CLI 和连续两次会话回放。主机侧用 Yosys、Icarus 和 vvp 对隔离环境实际生成的四份文件分别做综合前后回放。[逐项记录](standalone.json)中按完整库键和模块名核对 40 项公开调用，区分 `std.queues.fifo` 和 `std.stream.fifo` 等同名组件。私有叶只核对实例，不计入公开组件。验收[本机开发包](../stage136delivery/README.md)时，同一入口使用解包后的程序、示例和标准库。

补测同一 `dispatch` 工程的两种宽载荷，结果单列在 `wide_dispatch`。保持原九拍握手和停顿时序不变，分别为两个命令设置不同的高位操作码。129 位从标准输入逐拍送入，512 位从包内向量读取。512 位的 V1 会话先重放成功，再把第 7 拍沿后 `audit_data` 预期的第 511 位翻转；必须只交付前 6 拍、准确报告预期和实际值，修正后复用计划从初态完整重放。这两档比较仿真，不重复计入四种输出的 318 个观察时刻。

### 静态 ORC 单文件验收

在上述主机依赖之外需要 `readelf`。将 `jit` 指向[静态构建](../../docs/stage-7d3.md#静态单文件构建)的实际可执行文件：

```sh
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
python3 -m experiments.iteration.standalone "$jit" --static-orc
```

此入口先拒绝带有 ELF 解释器或 `NEEDED` 项的文件，再用只读挂载的程序和工程输入执行同一套检查。隔离环境不挂载任何系统库。结果增加 `static_orc`，逐项检查显式 ORC 的引擎和轨迹：13 个工程共 141 拍，含 RAM 的 `conveyor`、`alert_log` 和 `packetizer` 也须给出正确输出；`transport` 另查 58 个双钟事件。另用同一静态程序显式选择 ORC 完成上述 129 位和 512 位的派发及故障恢复；要重放 129 位报 `E_TARGET` 的旧结果，使用 `75f7ce8e` 的程序和检查器。

[千实例历史窗](../stage111/cases.py)另在一个隔离的 V1 进程中执行。首次两拍编译，随后 16,384 拍复用计划，与独立队列模型逐拍比对。故意改错第 1,025 拍沿前的预期值，并追加坏行；必须保留 1,024 拍正确前缀，定位第一个错误及源码位置。最后再次执行两拍，核对从初态重放、计划仍然命中。

### 正式库与冻结试用根对照

正式根的组件复测需要同一源码的 LLVM ORC 构建。将其路径赋给 `jit` 后继续：

```sh
python3 -m experiments.stage108 --compiler "$compiler" --orc "$jit" \
  --library-root stdlib >target/iteration/broadcast.json
python3 -m experiments.stage110.coding --compiler "$compiler" \
  --standard stdlib >target/iteration/gray.json
python3 -m experiments.stage110.coding.switch --compiler "$compiler" \
  --jit "$jit" --standard stdlib >target/iteration/switch.json
cmp experiments/stage110/coding/results.json target/iteration/gray.json
cmp experiments/stage110/coding/switch.json target/iteration/switch.json
python3 - <<'PY'
import json
from pathlib import Path
before = json.loads(Path('experiments/stage108/results.json').read_text())
after = json.loads(Path('target/iteration/broadcast.json').read_text())
assert (before.pop('key'), after.pop('key')) == ('trial.flow', 'std.flow')
assert before == after
PY
```

## 第 112 阶段的原始结果

- 四语言各 4,462 步、11 项错误与恢复，`changed reports: []`。沿用原来两档阵列的 24 项引脚超限，不算布线通过。
- 正式根的七档广播结果除导入键由 `trial.flow` 改为 `std.flow` 外，逐项与冻结结果一致。两项格雷码的逐位检查、两个工程和 80 次会话记录与试用根相同。当时的正式目录独立校验 5 个库键、16 个公开签名。第 124 和 126 阶段后为 7 个库键、27 个公开签名，第 140 阶段加入[额度与换钟例](../../examples/std/README.md#累计用量并区分刚好用完与超额)使用的五项，第 148 阶段补入[三组流式示例](../../examples/std/README.md#接收乱序响应按发出顺序交付)使用的七项。第 168 阶段再加入[成组仲裁](../../examples/std/README.md#一组传完再换源)，当前共 40 个。
- `cargo fmt --check`、`cargo clippy --locked --all-targets -- -D warnings` 通过。默认 `cargo test --locked --all-targets` 通过 560 项，另加 `--features llvm-orc` 通过 581 项。两版重复项不相加。默认构建的 11 项专项测试按下列命令单独通过；关闭默认特性的四套语法、展开、库和有符号回归通过 21 项。

```sh
out=$(mktemp -d)
export XUMI_STORAGE_DIR="$out/banks" XUMI_STORAGE_MCU="$out/mcu.json"
python3 -m experiments.stage8b.storage --export "$XUMI_STORAGE_DIR"
python3 -m experiments.stage8b.mcu --export "$XUMI_STORAGE_MCU"
cargo test --locked --release --test expansion_limits --test timing_scale \
  --test timing_preflight --test sim_expansion --test storage_vectors \
  --test storage_mcu --test hierarchy_perf --test port_widths -- --ignored --test-threads=1
cargo test --locked --no-default-features --test signed_words \
  --test syntax_regressions --test elab_regressions --test library_regressions
```

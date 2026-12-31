# 复核历史验收是否读取了后来改写的报告

[改名前的 57 组验收](pre_xumi.txt)依赖原文件名、生成标识、包锁或输入摘要。请用下列审计入口复跑：它在临时 Git 副本中执行 [固定修订](../holdout.py)的原测试和读取审计，其余测试在工作树运行。两组分别报告，任一失败均返回非零。直接在现行源码上运行旧测试会混用两个版本。
在仓库根用 Python 3.11+ 和完整 Git 历史运行。审计会**实际执行**指定的宿主测试，仍需各测试所列依赖。无参数时检查 `experiments/` 下名为 `test_archive.py`、`test_evidence.py`、`test_report.py`、`test_results.py` 的模块。追加模块名可缩小范围或检查其他入口。

```sh
python3 -B -m experiments.evidence_audit
python3 -B -m experiments.evidence_audit \
  experiments.stage64sta.test_archive experiments.stage66replay.test_archive \
  experiments.stage66route.test_route experiments.stage68hard.test_archive \
  experiments.stage68soft.test_archive experiments.stage70.test_archive \
  experiments.stage71.test_archive experiments.stage71.test_errors \
  experiments.stage74systems.test_systems experiments.verified_ram.test_devices
```

## 如何判断

- 通过 Python 的 `open` 审计事件记录测试导入、准备和执行时访问的已跟踪文件。按 `experiments/<目录>` 分组，每个“测试模块 → 外部文件”只计一次。目录不同只是候选条件，不等于两个验收版本。
- 测试读取本目录 JSON 或压缩记录时，逐个取其最近提交，以 Git 对照当时已有的跨目录文件与工作树。没有本组记录时，仅用测试文件的最近提交筛查，不能据此推断真正的冻结修订。
- 测试失败、空模块、跳过或有漂移候选时返回非零。按输出中的模块名、输入路径、对照文件和修订检查：是回放已发布的证据，还是同版联验？前者用[固定修订读取器](../evidence.py)绑定实际验收时的输入；后者独立运行并保留新结果。不能把审计推测的修订当成正式依据，也不能直接重写旧预期。
- 只观察本进程已执行的路径，后缀见[脚本](__main__.py)中的 `DATA`。同目录文件、其他源码格式、新增路径、子进程及未执行分支需另查。文件变动不代表使用的字段一定变动；只读同一旧文件也不能证明新程序已复验。

## 首轮排查

在 `a52a4322` 上，宿主抽查覆盖 616 个模块的 2,499 项测试。合并归档入口追踪，得到 844 个跨目录访问组合、295 个文件（含夹具与清单；部分早期批次未捕获 `.gz` 和 `.log`）。结合 Git 历史及调用点，第二条命令中的十个模块涉及三份后来改写的报告：

| 输入 | 读取方 | 原始影响 |
| --- | --- | --- |
| [60ram](../stage60ram/) | 70、71 的两个模块、74systems | 71 的 `test_scope` 停在报告摘要比较；其余三处没有检出数值差异 |
| [64ram](../stage64ram/) | 66replay、66route、68hard、68soft、verified_ram | 引用了重测报告，已检查字段仍一致 |
| [61](../stage61/) | 64sta | SG13G2 从 1.1.0 换到 1.2.0，端点表仍一致 |

将本脚本放入上述原修订执行第二条命令，44 项中 1 项失败，10 个漂移候选。绑定原版证据后同组 50 项全过（增加了回归检查），没有跨目录工作树读取。旧报告被修改与硬件出错是两个不同结论。

非 Python 入口另从 Rust、Shell、Makefile、HDL、Tcl 等 931 份文件中核对路径与动态拼接。8 处归档读取中有 2 处自身记录、2 处同期联验、3 处已隔离、1 处[布线审计](../stage135timing/coverage/)需固定第 52 阶段的基线；该文件当时尚未变化。可从以下清单和路径引用检查后续修改，另核对变量拼接、工作目录和隔离检出：

```sh
set -- '*.rs' '*.sh' '*.S' '*.tcl' '*.ys' '*.c' '*.cpp' '*.h' '*.sv' '*.v' '*.scala' '*Makefile' '*.yaml' '*.yml'
git ls-files "$@" | wc -l
git grep -nE 'experiments/[^[:space:]"]+\.(json|jsonl|csv|tsv|gz|lock|log|txt)\b' -- "$@"
```

## 原版失败与修复后的结果

工作树中被替换的示例源码、激励不会全落在上述报告筛查范围内。对同一批 616 个模块逐项核验，在 `a52a4322` 有 **20 个模块的 26 项测试失败**。其中一项是 [71b 的 RAM 报告](../stage71/README.md)；其余 25 项涉及历史电路、激励和首差位置，例如 UART、RLE、AXI、RV32 与读写存储器。修复后在 `fec2967e` 的代码上，原选取的 **2,499 项均通过，没有跳过**。这是归档相关抽查，不覆盖所有工程和外部工具。

从仓库根执行，使用完整 Git 历史和对应实验的工具环境，先构建 `target/release/xdl`。两份清单是原修订的测试选择器，不随测试新增而扩大。第一条复查[原失败项](evidence/a52a4322/failed.txt)，第二条按模块分进程复测[原抽样](evidence/a52a4322/sample.txt.gz)。

```sh
d=experiments/evidence_audit/evidence/a52a4322
xargs python3 -B -m unittest < "$d/failed.txt"
gzip -dc "$d/sample.txt.gz" | xargs -L 1 -P 4 python3 -B -m unittest -q
```

增加新测量时，按[防覆盖检查](../evidence_guard/README.md)将输出另存，不能替换上述选择器或发布报告。

# 41　分派工程映射后功能复测

## 事前约定

基线 `bd5a2d6`。[40b 的分派器](../stage40b/README.md)在两拍、三拍下均可接受四项请求。本轮直接仿真用于时序检查的 SG13G2 映射后 Verilog。约束、单元面积和实际路径另由 STA 核验，功能回放不加延迟。

- 从映射使用的固定典型角 Liberty 生成单元功能模型，拒绝换错模型。用 Icarus 单独解析网表，再载入[原引脚测试台](../stage40b/bench.sv)。不改变源码或综合设置，不从波形预设任何寄存器初值。
- 使用原 4,396 拍激励。核对全部 8,792 个沿前、沿后观测，包含首次复位、等待、取消、无效输出和排空。独立判据按接受时间、标签和输入计算响应。输出摘要也须与 40b 四种输出综合前后一致。缺一项或未知位均不通过。
- 在映射完成后的独立副本中断开请求最高位与其负载的连接，改接常零。按连续突发中首次仅该位有效的请求推导响应拍和错误值。另一副本把下游就绪接成常一，首次停顿时应出现比预期提早交付。逐例验证之前的全部观测及首个差异。故障不计入通过的设计。

## 从仓库根复跑

Python 3.11+ 可离线核对[两组独立预检](report.json)。完整重建需要默认 release、[SG13G2 标准单元库](../sta_probe/ihp/README.md#复现)、Yosys 和 ABC 0.52、Icarus 12.0。用 `XUMI_LIBERTY` 指向包含 `sg13g2_stdcell_typ_1p20V_25C.lib` 的目录。预检独立生成原始两拍字级和三拍门级映射，检验回放工具。与正式 STA 一起使用时应传入每套时序分析实际使用的网表和库。

```sh
set -eu
python3 -m unittest discover -s experiments/stage41replay -t .
cargo build --locked --release --bin xumi
log=$(mktemp target/preflight.XXXXXXXX)
python3 -m experiments.stage41replay.preflight --liberty "$XUMI_LIBERTY" --compare > "$log"
work=$(head -1 "$log")
python3 -m experiments.stage41replay "$work/rtlil-2" --lag 2
python3 -m experiments.stage41replay "$work/gates-3" --lag 3
```

[独立预检](preflight.py)的新目录内有 `report.json`、两个映射目录及各自的 `replay41/`。只允许 `--compare` 时编译器摘要不同，映射与回放文件摘要、外部工具摘要和结果均需一致。

正式时序驱动使用 `from experiments.stage41replay import replay, verify`。向 `result = replay(work, lag)` 传含 `mapped.v` 和 `map.lib` 的工作目录 Path，拍数选 2 或 3。返回的 `files` 要与时序报告绑定。仅向该目录的 `replay41/` 写入工艺库副本、原始网表副本、两份故障网表和仿真文件。完整激励保存在 `stim.txt`，故障复测按 `faults` 对应的 `events / 2` 截取前缀。离线用 `verify(result, lag)` 重算轨迹摘要，保留实际网表身份与源报告的独立检查。结果与证据边界见[回放报告](../../docs/stage-41replay.md)。

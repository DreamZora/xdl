# 设备日志刷新：独立修改与器件验收

按[预登记](../iteration/README.md)，复用 256×16 HX1K-TQ144 单块形状，另出一份日志修改题。候选不是语言新语义。基线 `b9e43c1a`，两份独立作答各自只读题面、起始文件和现有公开文档，各 15 分钟，最多两次公开诊断后修正。交卷后才比对独立参考。两种方案分别将变换放在寄存器之前或之后，行为与观察周期相同。

验收包括：

- 首次复位、全地址镜像、同址旧值、异址、独立停顿、冻结、最后一次写入紧邻复位、复位保留和末项排空。逐沿核对两个外部输出，区分实际写入和读回。
- 原程序通过解释器、双 RTL 和两级 RTLIL；用显式 `extensions/ice40/ram` 绑定字级映射，检查 16 条数据路径和有效硬块。以通用门图作超容量对照，错误模式不能用软逻辑冒充硬块。
- 固定管脚、时钟 25 MHz、种子 41，实际综合、布线、位流反解，核对原始数字模型启动与引脚、初值、同域和 I/O 路径；注入一位图像故障并恢复。保留面积、时序和来源证据。

## 从仓库根复查

以下命令复测更名前的历史结果。请先用 `git worktree add --detach .worktrees/replay/112-7eaade15 7eaade15` 检出迁移前的脚本与输入，在该独立目录中按原修订执行。

先构建 `b9e43c1a` 的默认 release 作为基线。复测用第 104 阶段冻结程序 `b2a5c61f`，测量脚本与显式包使用当前仓库。下列命令需要 [iCE40 工具链](../../docs/stage-11.md)和 Python 3.11+。可在进入历史工作树前从主工作树根用 `. .tools/env.sh` 设置路径；非重定位安装可设 `XUMI_ICE_ROOT=/usr`，重定位需要 bubblewrap。

```sh
work=$(mktemp -d)
for rev in b9e43c1a b2a5c61f; do
  mkdir "$work/$rev"
  git archive "$rev" Cargo.toml Cargo.lock build.rs src | tar -xC "$work/$rev"
  cargo build --locked --release --bin xdl --manifest-path "$work/$rev/Cargo.toml" --target-dir "$work/$rev/out"
done
x="$work/b2a5c61f/out/release/xdl"
python3 -m experiments.stage112 --baseline "$work/b9e43c1a/out/release/xdl" --compiler "$x" --out "$work/run"
diff -u docs/measurements/stage-112/logger.json "$work/run/results.json"
python3 -m experiments.stage112.signed --compiler "$x"
```

`before/` 和 `after/` 下的 `candidate/netmap` 记录四格式来源，`route/paths.json` 给出各物理时序段，`route/design.v.trace` 的 `W` 行是位流还原电路上的实际 RAM 写命令，`P`、`S` 分别为沿前和沿后。每次重新测量都用新目录。程序若检测到硬件与冻结对照不同会中止，应先复查差异而非直接沿用物理结果。结果见[器件报告](../../docs/stage-112.md)。

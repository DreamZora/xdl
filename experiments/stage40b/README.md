# 40b · 带停顿和取消的请求分派

## 事前约定

从 `cc77323` 的 [35b](../../docs/stage-35b.md) 取 65 位 8×9 两拍、8 路三拍两个 Probe。按 [40a](../stage40a/README.md) 的最终源码再查两拍。相同源码只计一次。Probe 保持原来的无复位、每拍采样结构，顶层用普通 Xumi 传递独立的交易有效位和 16 位请求编号。全零请求也要返回响应，Probe 本身的 valid 只表示非空。

- 在输入握手时预留名额。固定 4 个在途名额，包含管线内和已返回未交付的结果。下游满时保存返回，队列空时直接提供新返回的结果。不改内核时钟，不允许把下游停顿误当作内核停顿。满时恰好交付可同时接受下一笔。
- 上升沿前同时有效才握手。每笔输入在接受沿 n 后进入管线。无停顿时，沿 n+L 后可见，沿 n+L+1 交付。连续输入和连续交付应各达到每拍一笔。启动时先给复位。复位或取消期间屏蔽两端握手并在上升沿清空所有在途交易，包含已经有效但未交付的响应。结束后紧接新请求，保留无效槽内的旧数据，核对对外无泄漏。
- 用按接受时间排队的独立判据逐沿核对。连续、空洞、持续反压、同时进出、满后取消、在途取消、持续复位、交付同沿撤销、重新使用编号、跨 64 位和排空均须实际触发。按相同调度分别统计接受、取消、复位、交付、首个可见结果和对应握手延迟。
- 分别回放解释器、双 RTL 及两种直接 RTLIL。硬件各验综合前后，另查元数据、综合后状态代价与组合环。至少对标签错拍、停顿期间覆盖、取消后旧结果泄漏做实际故障注入，核对首差。独立 Probe 的三角时序与调用方的功能和资源各自报告。此项不改变语言与库。

## 首轮回放后的补充检查

有限序列从首拍复位开始。为检查任意旧状态，在两种直接网表上增加独立的有界二态 SAT 检查。第 1 帧分别只给复位或只给取消。允许任意初始寄存器值，后续输入任意时第 1 到 L+2 帧不得出现输出或已缓存响应。然后分别检查清空后紧接高位请求的首个响应和下游挡住一拍后的保持。标签、覆盖与取消故障的对应检查必须能找到反例。预探测在两拍字级网表验证了取消后第一笔响应的帧号。

## 复测

从仓库根执行。基线约定 `53f94cd`，工程 `4bf2bab`，四格式 `ee11381`，有界检查 `65baa47`，实测 `101da9d`，短测 `3073340`。离线测试用 Python 3.11+，短测加 Xumi 0.6.0 release。完整复测另需 Yosys 0.52 和 Icarus 12.0。两次独立回放的结果和证明摘要逐字节相同。见[阶段报告](../../docs/stage-40b.md)。

```sh
set -eu
python3 -m unittest discover -s experiments/stage40b -t .
cargo build --release --locked --bin xumi
python3 -m experiments.stage40b.short --compiler target/release/xumi
mkdir -p target/stage40b
python3 -m experiments.stage35b.generate 65 8x9 --fused > target/stage40b/Probe.xum
target/release/xumi experiments/stage40b/Dispatch.xum --lib target/stage40b/Probe.xum \
    --events experiments/stage40b/short.jsonl
log=$(mktemp target/stage40b/summary.XXXXXXXX)
python3 -m experiments.stage40b --compiler target/release/xumi --jobs 6 --compare > "$log"
python3 -m experiments.stage40b.proof "$(head -1 "$log")" --compare
```

每次在 `target/stage40b/run-*` 新目录内保存临时文件。完整回放与形式检查分别生成 `results.json` 和 `proofs.json`。切换编译器仅允许其本身的摘要变化，网表、映射、输入、输出及硬件工具摘要仍须一致。短测用两拍核心，另验不合法的调用延迟和合法但错配的调用延迟。完整回放会自动匹配两种方案。实际使用请从[绑定后的工程](../../docs/stage-40b.md#生成绑定后的工程)开始，避免独立设置两个参数。

## 错配后的工程约定

[短测](short.py)中，直接给两拍核心的外层传 `-P L=3` 会编译通过，到事件 8 才检出 `present` 错误。为防止手动错配，追加一条生成工程的入口。只选归约方案，核心源码与原始内核逐字节一致，外层默认值、约束、工程参数和独立事件预期同步生成。依赖核心单独锁定。

- 改外层清单到另一个合法延迟，要求编译期拒绝。仅换核心文件，要求旧锁拒绝。若绕过旧锁重建，事件预期仍须检出错配，失败后不能发布错误的锁。
- 两种延迟分别从原始状态重放、注错、恢复确认。保留直接绕过生成器的原始失败。此项不修改编译器、清单格式或内核端口。

[绑定与反例实现](project.py)见 `aa87ea6`。运行 `python3 -m experiments.stage40b.project --radix 8x9 --out target/dispatch2`，三拍选择 `--radix 8` 并另用空缺路径。只对临时副本换错参数与文件。新目录包含可用 `python3 -m xumi_tools project target/dispatch2/xumi.toml --compiler target/release/xumi --events --locked` 再查的带锁工程。

保留默认短测。加 `--full` 另建工程，在写锁和恢复后检查完整 8,792 个事件，包含停顿、取消、复位和排空。[带锁命令归档](locked.json)仅省略两套工程的签名正文，保留其摘要。离线测试从独立预期重算完整事件报告摘要。

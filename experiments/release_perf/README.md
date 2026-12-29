# XDL 1.0 实际程序的编辑与重放回归

## 计时前约定

对照[已验开发版](../integration/production.json)中的 B（程序 `3aaec237`）。A 与 R 指它的两个独立进程。B 指 1.0 实包程序。LLVM 21 版只做独立功能核对，另记身份。正式程序与开发版的版本标识不同。原始样本保留全部轮次和同版波动。本次检查版本迁移，不能将未超过风险线解释为性能等效，不能将端到端结果解释为纯仿真内核提速。

1. 先查三个程序与功能。对照独立队列、流水线、组合 ALU 的 V1 逐字节回复。解释器和 ORC 各自核对可用输入、批界前缀、首差和修复。分别拒绝无 ORC 的默认程序、显式时钟请求和 129 位请求，核对显式重试。保留两种显式事件和重复输入行为。
2. 正式测量只在其他构建和测试结束后开始，开测一分钟负载低于 12。先编辑再重放，两项各在逻辑 CPU 10、12 分别实跑。固定同一客户端和对应子进程的亲和性。编辑用原有核心调度组。记录共享机负载、等待和全部失败，无选择地保留记录。
3. 复用[编辑协议](../stage86reuse/README.md)。R6c 和 N4b 两工程分别检查冷热构建及 CLI 的来源、签名和两种 RTL。每窗每工程 102 轮、每轮 11 步，保存改动到完整核对为止。每步墙钟与进程 CPU 看逐轮 B/√(AR) 的中位数，超过 1.05 与同版波动的较大值为回退，同版波动超过 1.10 时单列未定。各步等待 P95 与每工程峰值超过较大基线 10% 为风险。保留首次错误与首次恢复，不能用有效编辑的收益抵消。
4. 复用[长短交错协议](../stage87mixed/README.md)的直发方式。每窗五工程各 102 轮，每组新建进程分别请求源码、首次计划、长重放、复用、首差、修复与再次长重放。第 97 个有序等待值或最大累计 VmHWM 超出较大基线 5% 标为风险。分列两次长请求的墙钟与 CPU 相对 A 的逐轮变化中位数，以及相对 R 的结果、R 对 A 的绝对波动。沿用原双参照提速判断，另按镜像规则逐项标记变慢。两窗同一位置同一指标都变慢或尾部重复越线时优先定位，原始单窗风险保留。
5. 吞吐按每次长请求的完整行数除以写入至收完全部回复的实际秒数。每种电路和请求分别列发行程序的最低观测值与中位数，包含读取、解析、采样、比较和传输。最低观测值只覆盖本次样本，不保证任意环境下的下限。

实跑要求 Linux x86-64、Python 3.14、读 ELF 的 readelf、已构建的三个程序、LLVM 21 共享库及原两个系统的固件工具，具体输入由既有脚本生成。离线复核不启动计时。

## 三工程交付观察

编辑、混合回放结束后仅用正式程序做独立的一次交付，每工程按 SV、Verilog、字级 RTLIL、门级 RTLIL、netmap、联合核验运行六个命令。固定 CPU 2，每个命令另起 GNU time 收集峰值。墙钟包含启动 GNU time 至退出，包括写文件和核验，不包含在父进程另算的外部摘要。各程序的执行耗时相加，峰值取最大值。输入、产物和核验回复均与[既有完整交付基准](../integration/delivery/production/controls.json.gz)逐项比对。单轮无性能方向结论，不能将前次开发版的双窗结果归给本次实包。

## 从仓库根执行

先[重建对照程序](../integration/README.md)，准备发行包程序和选配的 LLVM 版。以下 `work` 使用尚不存在的目录。第二条 Python 命令需要独立窗口，第一条只核对功能。省略复核命令的目录参数时读取本目录下的 `results`。

```sh
base=target/production/B/target/x86_64-unknown-linux-gnu/release/xdl
release=target/v1/one/dist/kit/xdl
llvm=target/v1/one/jit/release/xdl
work=target/v1/perf
python3 -m experiments.release_perf control "$work" "$base" "$release" "$llvm"
python3 -m experiments.release_perf measure "$work" "$base" "$release" "$llvm"
python3 -m experiments.release_perf.report "$work"
python3 -m unittest discover -s experiments/release_perf -t .
```

## 首次计划的附加诊断

正式混合回放两窗的 ALU 首次两行请求均高于 5% 尾部线。另在 CPU 10、12 各跑 102 轮流水、ALU、显式事件，三程序按原六种顺序轮转，每次新建 V1 进程。各轮交替先直发或先等待标准输入。每个进程只做源码、首次两行、同两行直接复用，查看各自的 P95、配对 CPU 差异、调度等待和两次仿真请求的次缺页增量。预期逐字节重建。这里只探查差异所在的时段，既不修改原判，也不能确定哪一份机器码导致差异。

诊断复核用 `python3 -m experiments.release_perf.diagnose`。重新生成请在完成原始回放的另一个工作目录中使用以下命令，复查传该目录。原始用时和补测分别报告。

```sh
python3 -m experiments.release_perf.cold "$work/cold.json.gz" "$base" "$release" "$llvm"
python3 -m experiments.release_perf.diagnose "$work"
```

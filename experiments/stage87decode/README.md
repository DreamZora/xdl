# 87b　频变输入、流水线与 JSONL

[87a](../../docs/stage-87a.md)在计数器上观察到解码占插桩总时间约一半。这里固定 RC2 源码、静态实包和 LLVM 21 构建，另在独立目录试验一处十进制转换。所有源码修改只在临时构建目录进行，隔离构建不得交付。先重建原版，要求 SHA-256 与实包一致。见[五份构建记录](builds.json)。

- [Pipeline](../../examples/pipeline/next.xdl)两级流水用隐式步进及显式事件，另选 [Alu32](../../examples/rv32/Alu32.xdl) 作组合运算对照。Python 用旧值递推流水，算术按 32 位截断。每行都查全部输出，隐式流水从第二拍开始再查沿前。事件从未知状态开始，在第一个有效沿同步复位，两级同时采样提交。反复复位，分别保留时钟相同和翻转的事件。两份事件轨迹用同一时钟与复位序列，一份每行换输入，另一份每八行换数据及有效位。两者输出、编码长度也会改变，不能单凭差值推算内部复用收益。
- 各进程先执行无激励的 V1 构建请求。计时顺序为首次两行建仿真计划、命中计划重放 2、256、4,096 和 16,384 行、第 1,025 行首差接语法错、修复重放两行。成功回复逐字节核对计划、定义、全部观测、引擎和计数。错误核对完整正确前缀、源位置、激励位置、相位、预期和实值。另在计时外查第 1,024 行、沿前沿后同时错、11 种非法值与重复键、19～39 位十进制数、静态及显式事件和 129 位设计拒绝 ORC 后显式重试。拒绝不计作仿真通过。
- 唯一候选替换现有纯 ASCII 数字分支中的转换。1～19 位整数先解析为 u64 再转 BigUint，20 位起走原路径。保留原 JSON 解析、RawValue 验证、合法性、重复键、端口、范围和首差检查。基线 A、重复基线 R 为同一静态实包，B 为无插桩试验版。静态探针沿用 [87a 区间](../stage87counter/README.md)，补齐事件分段，将首次仿真器和输出槽创建计入 model。解码含按行读取、JSONL、键及值构造。分段总耗时、单项及其占比均只作定位。
- 仅隐式输入再比较同一 LLVM 程序的解释器和 ORC，另建只打印原计划 OrcTimings 的探针。命中时必须复用同一份 lower、parse、optimize、compile 数值，不重复计为编译。首次请求包含计划创建与执行，但不含进程启动及首次源码构建。每次重放仍需读文件、解析、打包、比较、编码和传输。
- 两窗分别绑定 CPU 10、12，客户端和子进程同核，各 12 轮。工程顺序轮换。无插桩 A/B/R、两份静态探针、三份 LLVM 运行分组交错。三方的六种顺序各两轮，双方正反各六轮。计时从写入请求到收到完整回复，另读 Linux 子进程 schedstat 的 CPU、调度等待与进程 VmHWM。短请求 CPU 可能因调度记账粒度为零，CPU 比较仅取最长档。每轮记录一分钟负载，按共享环境诊断，不认定整机低干扰。
- 主要判据为最长档两个窗口逐轮 B/A 相对变化中位数，噪声取 R/A 相对变化绝对值中位数。两窗墙钟和 CPU 都快于噪声、换参照仍同向，再检查尾部和内存。P95 是 12 次的最大值。冷建模、最长档、错误、修复的 P95 或峰值相对两基线较大者增幅超过 5% 就保留风险，不自动升级默认。ORC 沿用 [7d.4](../../docs/stage-7d4.md#测量与判定) 两窗相邻两档对静态和同构建解释器的配对收益都超过各自 3 × MAD / P50，另查冷建两行 P95。只查 V1 实测范围内的交叉点，不预测更长输入和已打包复用。

## 从仓库根复核

离线需要 Python 3.14、含 `612db20c` 的本地 Git 历史与本目录数据。[历史输入](../example_history.py)提供当时的两份电路。复算重建激励及正确回复，检查样本、输入摘要和首差，不重跑程序。

```sh
python3 -m experiments.stage87decode.report experiments/stage87decode/samples.json.gz \
  --short experiments/stage87decode/short.json.gz
python3 -m unittest discover -s experiments/stage87decode -t .
```

重新采集需要 Linux x86-64、可绑核窗口、完整 Git、Rust 1.99、Cargo 离线依赖、LLVM 21.1.8 和 [83 阶段构建](../stage83build/README.md)。指定新目录、新输出文件。单独预留窗口，避免并行编译、回放和其他性能采集。

```sh
export LLVM_CONFIG=llvm-config-21
python3 -m experiments.stage87decode.build target/stage87b
python3 -m experiments.stage87decode target/stage87b \
  target/p83build/one/dist/kit/xdl target/p83build/one/jit/release/xdl \
  --out target/stage87b-replay.json.gz
python3 -m experiments.stage87decode.report target/stage87b-replay.json.gz
```

## 追加短请求

首轮四组长输入均提速，但隐式流水、组合运算及每八行换数据的事件共四项冷建、错误、修复 P95 超过风险线。保留原始两窗，不用新数据覆盖。每窗每组另跑 102 轮、六种无插桩三方顺序各 17 次。同一程序和输入，删去 256 行起的三次成功重放。四次依次为首次建计划、两行重用、第 1,025 行首差及两行修复。按 nearest rank 取第 97 个顺序统计量为 P95。四次分别与 A、R 中较大的 P95 比，超 5% 继续保留风险。此项只检验短会话，无法排除长重放后的差异。

```sh
python3 -m experiments.stage87decode.short target/stage87b \
  target/p83build/one/dist/kit/xdl target/p83build/one/jit/release/xdl \
  --out target/stage87b-short.json.gz
python3 -m experiments.stage87decode.report target/stage87b-replay.json.gz \
  --short target/stage87b-short.json.gz
```

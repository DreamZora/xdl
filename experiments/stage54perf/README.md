# 54f　默认编译与解释执行的配对测量

## 采集前约定

同主机用 Rust 1.99.0、同一 Cargo.lock、默认特性和 release 参数构建 `c960e7b` 与 54b 最终候选。以 8×8 无符号全积为载荷，输入和积各有一级寄存器，同步高有效复位。全量轨迹按沿前旧值、沿后提交检查，覆盖非零、回绕输入与中途复位。无包使用单文件。多文件用两层显式逻辑导入，包括传递依赖。两种电路分别与自身配对，逐拍答案相同，不把层次差异归为包开销。

| 配对 | A | B | 对照目的 |
| --- | --- | --- | --- |
| plain | 旧版单文件 | 新版同一单文件 | 检查无库路径 |
| exact | 旧版逐键绑定 | 新版逐键绑定 | 检查已有多文件路径 |
| roots | 新版逐键绑定 | 新版两个显式目录根 | 同一文件和绑定，不同查找方法 |
| lock | 当前工程工具逐键绑定 | 当前工程工具显式扩展包 | 在常驻 Python 中解析并核验已有锁，单列额外包清单与摘要工作 |

前三组每次计时用独立工作区的相同相对路径，Rust 子进程清空环境并禁用 PATH 查找。完整请求固定，变更只在指定运算位置和绑定入口。文件写入、准备激励、调用后的独立校验均在计时外。

- 新 V1 进程从启动到首份 SV 完整返回为冷构建。操作系统页缓存不清空。随后在同一会话重复基准，检查复用。用内存覆盖引入未定义标识符，从写请求到完整错误返回为首错。改为结果异或 1，从提交到完整 SV 和短轨迹返回为增量修改，再切回并复查原结果。记录实际重建和复用定义。
- 另起交互 CLI 进程执行短轨迹。分别记录从启动到首条完整输出和首个非零正确结果的耗时，核查复位与后续行。会话回放用已预热的解释计划，计 4,096 拍含文件读入、检查和 JSON 传输的端到端吞吐。Linux 读取完整回放后仍存活的 V1 进程 `VmHWM`，单位 KiB，不把父进程峰值计入。
- 单列工程工具的额外工作。预先生成锁，随后按相同库成员测 `resolve(..., compiler=...)` 与 `verify_lock()` 总耗时。扩展包清单由工程工具读取，Rust 仍只接收源码入口。锁的字节不同，绑定与实际消费成员应一致。

每组先做一对预热，随后 12 对，奇偶交替 AB、BA，各轮轮换组顺序。固定同一允许的逻辑 CPU，记录主机负载，保留全部样本。报告双方中位数、逐对比值中位数、绝对中位差和方向计数。以时间或内存的 B/A 为成本比，吞吐用 A/B。若配对成本比中位数大于 1.15，偏离 1 超过两倍比值绝对中位差，且至少 10/12 对变差，先检查阶段和输入，再独立复测。小样本只用于定位，不能声称等速或推断所有工程。物理实现、面积、时序、JIT 及大工程容量不在本次延迟对照内。

## 复测

从仓库根执行，需 Linux、Python 3.11 以上、Rust、Cargo、Git 与 tar。下面在临时目录仅取出两个修订的构建输入。若为当前实现复测，将 `4325f221` 换成相应提交。可用 `--cpu N` 选择允许的逻辑核，`--rounds 2` 仅作冒烟。

```sh
set -eu
python3 -m unittest discover -s experiments/stage54perf -t .
work=$(mktemp -d)
for rev in c960e7b 4325f221; do
    mkdir "$work/$rev"
    git archive "$rev" Cargo.toml Cargo.lock build.rs src \
        examples/orc_edits.rs examples/orc_replay.rs examples/engine_reuse.rs |
        tar -x -C "$work/$rev"
    (cd "$work/$rev" && cargo build --release --locked --bin xumi)
done
python3 -m experiments.stage54perf \
    --old "$work/c960e7b/target/release/xumi" \
    --candidate "$work/4325f221/target/release/xumi" \
    --out "$work/perf.json"
```

归档的 `rows` 记录纳秒和 KiB。`proof` 绑定逐项完整回复摘要，激励与源码摘要在 `inputs`。汇总时间单位为 µs，`replay` 为每秒样本数，`rss` 为 KiB。协议首错是编辑提交到 `E_NAME` 返回。首个正确结果分别测 CLI 第 1 个复位样本和第 3 个非零输出，均读完整行。修复结果另看 `edit`，包含 SV 和全部 8 个短样本。长轨迹走 `stream_trace=true`，要求 `plan_reused` 为真。

`python3 -m experiments.stage54perf.audit --compiler "$work/4325f221/target/release/xumi" --scopes` 用 Linux strace 独立检查两次 V1 请求和 Python 层文件打开次数，需支持 `AT_SYMLINK_NOFOLLOW` 的追踪输出。另核对撤去依赖后的拒绝、修改成员后的锁失效与还原恢复。计时运行不加载探针。初次数据来自 `0623d246` 的 Rust 源码、 `17f1f288` 的工程工具和 `a7ccb7fc` 的计时入口。复现初版需要去掉 `--scopes`，在单独目录取出相应修订的 `xumi_tools` 与当前的测试目录及 `experiments/stage51timing/Product.xum`。Python 打开次数只计算工作区中通过 `Path.open` 读取的文件，不含 Rust 子进程。

合并数据对应 Rust `4325f221` 与工程层 `e866ed04`。两次独立启动同一命令分别生成 `scopes/main.json` 和 `scopes/recheck.json`。完整命令里的 `--out` 自选新路径，避免覆盖已提交样本。额外定位用 `python3 -m experiments.stage54perf.isolate --compiler "$work/4325f221/target/release/xumi" --cpu 8`。在一个已热的会话里，三种输入顺序的六种排列各跑两轮。每次连续 8 个错误请求，组内及组间依次取中位数。首次错误和后续重复错误分开判断。实际使用时指定本机允许的逻辑核。

## 只复测工程工具

`identity/` 对应工程层 `e60f1169`。Rust 仍用 `4325f221`，只重复工作区解析和验锁。以下命令沿用前面构建的候选程序。归档使用逻辑核 8，运行时按本机可用核选择。故障探针另需支持硬链接和目录符号链接的临时文件系统。

```sh
compiler="$work/4325f221/target/release/xumi"
for run in main recheck; do
    python3 -m experiments.stage54perf --lock-only --candidate "$compiler" --cpu 8 \
        --out "$work/lock-$run.json"
done
python3 -m experiments.stage54perf.audit --lock-only --compiler "$compiler"
```

常规配对使用完全相同的输入。额外故障探针临时收窄公开包范围，将调用方的私有依赖经未登记的硬链接引入，检查工程工具给出的失败原因。随后保留目录中的硬链接，恢复原始导入和清单，要求原锁重新通过。另查含符号链接的父路径归一。故障注入与恢复均在计时外。

# 79　双时钟事件与编辑延迟

遵循[78 的两窗口判据](../../docs/stage-78perf.md#第-79-阶段首轮方案)，定位原预览 A、原 RC1 B、重复预览 R。复算和采集均从本地 Git 修订 `d41774d3` 读取 [77 的四份摘要](../stage74/rc/runs.json.gz)，用它们检查实际程序和 R8 输入。

- R8 沿用原固件与 2,048 个显式事件，逐行核对全部六个外部信号和完成记录。预热后每窗口 12 个三元组，六种次序各两次。先用原探针核对并保留原内核边界。另在临时源码副本的测量示例中分别累计事件推进与输出复制的墙钟和线程 CPU，另计解码、编码、构图、计划、检查、写出。插桩探针只辅助定位，不把逐事件计时开销当作原内核成本。首次错误预期须被检测。
- V1 每次启动新进程，先跑一行，再从初态重放全部事件。检查定义、计划复用和完整响应。单列请求送入、到首个响应字节、从首字节到完整行、程序外检查。响应期间可能包含剩余序列化、管道等待和父进程调度，不据此推断纯传输带宽。主指标是从发请求到读完整行，与原脚本一致。
- [三文件编辑](../stage74edits/)每窗口 101 轮，每个身份独立目录和长会话。每一步轮换 A/B/R，版本先后和冷热顺序交错，保留初次、首建、换宽度、镜像、约束、源文件、错误与改回。每个版本 1,010 次连续编辑，逐次与新进程独立检查。记录从保存到完整行、校验完成、峰值、回复字节、重建与恢复。重点复查常驻换宽度和新进程首错的 P95，按原 `1 + max(5%, 3×MAD/P50)` 比较，分别给出两份预览对照。
- 每个窗口先做三段五秒预检，再选同一物理核上一个线程运行，监测线程避开该物理核。按 [79a](../stage79a/) 复查主机、同核兄弟、并行构建和频率策略。每次保留原始记录。若预检不通过，仍按同一合同在当时最空闲的候选核上做诊断，整窗禁止判定提速。没有两个有效窗口、方向不稳、波动或尾部异常时保留原结论。

## 从仓库根重测

准备 Linux x86-64、Python 3.11+、Rust 1.99，系统需要提供 `/proc` 进程记账、CPU 拓扑、调频策略及进程时钟。用同一工作区的 [74 探针](../stage74probe/README.md)原始构建产物。若需要重建，请先按 74 分别对冻结的预览及 RC1 源码树执行 `python3 -m experiments.stage74probe`。要复现本档案，须与原程序、探针摘要一致。补充分段探针从临时探针目录复制，检查原始文件清单后只改其中的测量入口。严禁在性能窗口里另行编译。

```sh
a=target/p74/diagnostic
b=target/p74/rc-probe
work=$(mktemp -d)
python3 -m experiments.stage79events.build --original "$a" --out "$work/a"
python3 -m experiments.stage79events.build --original "$b" --out "$work/b"
python3 -m experiments.stage79events \
    --preview target/deliver/preview/dist/kit/xdl --candidate target/deliver/rc/dist/kit/xdl \
    --original-a "$a/release/examples/stage74" --original-b "$b/release/examples/stage74" \
    --extra-a "$work/a/release/examples/stage74" --extra-b "$work/b/release/examples/stage74" \
    --out "$work/run"
python3 -m experiments.stage79events.report "$work/run"
```

复核归档不需要可执行程序。报告的 `excluded` 非空时，该窗口只作诊断。P50 和 P95 的二元数组单位是纳秒。完整记录还保留每次在 CPU 上的耗时、调度等待、两种内存计量及各次返回摘要。

```sh
python3 -m unittest discover -s experiments/stage79events -t .
python3 -m experiments.stage79events.report
```

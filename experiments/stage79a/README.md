# 79a　拆分四输出与双 RTL 交付

依[审计判据](../../docs/stage-78perf.md)先复查最值得定位的两条交付路径。用原预览 A、静态 RC1 B、重复预览 R，不混入 F47 库修复或 F48 路径修复。只评估原交付差异。工程与镜像沿用 74，统一使用相对文件名以便按字节比较。每组先对照输出摘要、正确文件、合法空白、过期映射和截断的 RTL。上面四种检查分别留存，主时延仅含正常交付。

1. 预热两份程序后，按 78 的三个五秒窗口选核，另起线程在不同物理核采样。没有合格核就保留原因，最多尝试两个独立窗口。每窗口每工程执行 12 轮，三种身份六种次序各两次。预览和候选同核逐进程交错，两个窗口可使用不同物理核。各进程显式检查调度核、调度等待、用户和系统 CPU 时间、墙钟和峰值。首个错误中断，保留失败信息。
2. R6c 分别测 SV、V、字级、门级、netmap 及校验，N4b 分别测 SV、V、map 和校验。每次删除上轮输出再生成，时间包含新进程和文件写入，测量后再验完整摘要。总时间为交付各项墙钟之和。独立测量两轮，记录兄弟线程占用、负载、并行构建和调频策略，门槛及方向沿用 78。若任一窗口环境不满足、同版偏差超过 10% 或换参照反向，则保留风险。
3. 不在此处裁决 R8 事件、V1 或编辑。实际交付总耗时是主要比较，分项仅用来定位。即使没有可重复的版本回退，也记录最慢环节供后续优化试验。

## 复测

归档有两份原始 JSON 的 gzip 副本。[观察报告](../../docs/stage-79a.md)区分诊断和可作版本判断的测量。复算使用标准库，重新测量另需 Linux 的 `/proc`、`pidfd_open`、CPU 拓扑与调频信息、[74 的系统输入](../stage74systems/README.md)及两份静态交付程序。

```sh
python3 -m unittest discover -s experiments/stage79a -t .
python3 -m experiments.stage79a.report
d=$(mktemp -d)
python3 -m experiments.stage79a --preview target/deliver/preview/dist/kit/xdl \
    --candidate target/deliver/rc/dist/kit/xdl --out "$d/run"
python3 -m experiments.stage79a.report "$d/run"
```

每个程序从调用前计到内核报告进程退出，使用 `wait4` 汇总子进程用户与系统 CPU 时间和最大 RSS，`schedstat` 留调度等待。CPU 时间字段为两者合计，未分别归档。合法重排、旧映射与截断文件另在预热时核对，未并入时延。每轮保留完整输入、输出和对照回复摘要。窗口的 `excluded` 非空时仅用于排查，新的测量不得覆盖既有记录。

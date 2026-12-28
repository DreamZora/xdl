# 87c　长重放之间的短反馈

本合同在正式采集前登记。沿用 [87b 的构建](../stage87decode/builds.json)和[解码试验](../stage87decode/build.py)。A 是 RC2 静态实包，R 是与实包逐字节相同的独立重建，B 是只改 1～19 位无符号十进制转换的静态试验。三者均无插桩，显式指定程序，核对完整摘要。LLVM 版仅作功能对照。

## 样本与判据

- Linux 上先 CPU 10 再 CPU 12，客户端与被测子进程同核，预留串行窗口。每窗每组 102 轮，组顺序轮转，A/B/R 的六种次序各 17 轮。每次新起一个 V1 进程，依次请求无激励源码冷建、首次两行建仿真计划、长重放、两行复用、第 1,025 行首差、两行修复和第二次同长重放。每行从写入请求计到读完回复，原始记录另存首字节、余下读取、子进程 schedstat CPU、调度等待和每次回复后的累计 VmHWM。启动命令在计时外，第一次请求可能含进程启动余量。每轮记录一分钟、五分钟和十五分钟负载。共享机诊断不作低干扰承诺。
- [87b 四组](../stage87decode/__init__.py)保留相同源码、输入、成功回复及错行，各长 16,384 行。新加 [Pairing](Pairing.xdl)，使用三个显式传入的 [Fifo2](../../examples/fifo2/next.xdl) 特化，数据 129 位、标签 11 位，独立到达的时间戳 64 位，交付计数 8 位。长 4,096 行，独立 Python 队列按沿前配对交付、同沿补入和同步复位计算，按当拍背压重新求沿前值。所有轨迹从初态开始。字节核对覆盖所有输出、未知值、计数、计划命中、定义复用、激励和源位置、诊断、正确前缀与修复。错误本身没有计划命中字段。计时外另查第 1,024 行及多端口非法整数、重复键、溢出。用相同系统的 128 位配置执行 LLVM ORC 的真实批界，129 位配置检查受控拒绝并显式重试解释器。解释器按行执行。
- 两次长重放分别按 87b 判据审查。各窗各组的墙钟、子进程 CPU 均须满足逐轮 B/A − 1 中位数小于 −median(|R/A − 1|)，改用 B/R − 1 的中位数仍须小于零。短请求 CPU 可能为零，不作判据。另查每个位置的墙钟 P95（第 97 个顺序统计量）和该位置截至当时的子进程最大 VmHWM，B 比 A、R 中较大者增加 **超过 5%** 即标风险，源码冷建也查。整个试验须功能全过、所有长项过线且无一项风险。不得合并两窗口、两次长请求或用长项收益抵消短项。记录失败与未执行项，保留所有轮次，不剔除离群样本，不改变默认程序。

## 从仓库根复测

归档复算用 Python 3.14。重建所有输入、成功回复和首错的字节摘要，按测量次序核对每条请求与回复。原始纳秒、KiB、负载和程序身份保存在 gzip 压缩的 JSON 中。重新审查风险时请保留旧归档。

```sh
python3 -m experiments.stage87mixed.report experiments/stage87mixed/samples.json.gz
python3 -m unittest discover -s experiments/stage87mixed -t .
```

重新采集需 Linux x86-64、CPU 10 和 12、[83 实包与 LLVM 版](../stage83build/README.md)、[87b 隔离目录](../stage87decode/README.md#从仓库根复核)。使用原静态实包、独立重建的 original 与试验版 fast。复用已有相同摘要的程序可跳过构建。若重新构建，在空目录下按 87b 合同准备 Rust 1.99、LLVM 21.1.8 和离线依赖。

```sh
export LLVM_CONFIG=llvm-config-21
python3 -m experiments.stage87decode.build target/stage87c-build
set -- target/stage87c-build target/p83build/one/dist/kit/xdl target/p83build/one/jit/release/xdl
python3 -m experiments.stage87mixed "$@" --check
# 独占计时窗口。换用未占用的新文件名。
python3 -m experiments.stage87mixed "$@" --out target/stage87c.json.gz
python3 -m experiments.stage87mixed.report target/stage87c.json.gz
```

`--check` 仅运行功能对照。`--out` 再做同样的对照，之后运行计时，并在结束时复核输入与程序身份。计时用普通 V1 文件请求、默认解释器，不能据此推断按批预打包的内核速度。数据中 `source`、`cold`、`long`、`reuse`、`error`、`repair`、`again` 依次对应七项请求。子进程峰值为内核报告的进程累计高水位，无法归因为某一次请求的新增分配。首差含 1,024 行正确前缀的执行、验证和传输。

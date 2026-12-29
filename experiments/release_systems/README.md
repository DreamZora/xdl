# XDL 1.0 系统验收

[正式结果与边界](../../docs/1.0-systems.md)按工程列出覆盖范围。MCU [首次超时](first-attempt.json)单独保留。测试重算原始启动记录的摘要，检查完整复跑使用了相同的脚本、工具、程序和配置。完整组的命令、短测命令与只复查历史的 N5 分开核对。

## 执行前约定

在拟交付修订的干净检出运行。用包内静态程序及同一源码的 ORC，执行前后核对身份。比较[原系统合同](../../docs/release-checklist.md#同一候选的三份系统记录)中的实际可观察结果。成本保留当次记录，不用于跨版提速结论。只要程序、输入、正常观察、注错首差或恢复不能核实，即停止验收。保留首次失败和拒绝，不拼接不同程序的结果。

- [MCU](../stage72mcu/)九组复核 R5 两种互连、机器态与中断、流水线停顿、DMA、共享 RAM、优先级、缓存与硬件。分别核对提交、握手与响应，保留短回放和故障。
- [共享存储计算阵列](../stage72npu/)实编固件，检查轮询与中断的正常、错误重试、两个任务、缓存交接、数值结果、应答、落地、完成及恢复。逐拍重放四套 SV。N5 按原验收只查历史归档，不能据此承诺上游新版本。
- [双时钟整机](../stage72fpga/)重放三套固件、四种输出综合前后、ECP5 适配与 HX1K 外设位流。分别保留原模型缺口、错误分频及换脚的第一处差异。本项仅做数字仿真和原有覆盖范围内的时序估计。
- [三套原生与四项扩容](../stage72scale/)核对成功点和后一档守卫，保留 99 套轮询完整 8,059 拍和 155 套双时钟短测的区别。核对每套的首错、修复、撤销和模型复用。沿用原 3 GiB 和 180 秒限制。
- [六组独立复验](../stage82/)包括两版双时钟采集、三种带停顿查询、离线工程、编辑器和系统含沿前轨迹。ORC 在该组只检查受控拒绝。不得用错误回执抵充正常轨迹。
- [连续视频](../video/)短集重放解释器和四种输出综合前后，保留窗口错位、梯度错误、漏尾、漏像素、漂移及停顿六种故障。另跑 2,048 帧连续随机灰度流。每帧 7×5，固定随机种子，只有开头复位，加入输入气泡和输出背压。按接受顺序独立计算每个卷积结果，每帧必须实际交付 15 个有效窗口。核实每拍沿前与沿后全部引脚。将倒数第二帧尾部有效交付前的强度期望翻转一位，核对完整正确前缀、首差和还原后整条轨迹。长流单独计为解释器结果。

开发程序试跑、RC2 归档和正式版执行分别计数。历史归档仅作独立预期或对照。

## 从仓库根复查

完整 Git 历史和 Python 3.14 可执行离线复算。验收工具脚本放在本仓库，实际执行取自发行修订的干净检出。程序身份对应[两个重建目录](../release/build.json)。

```sh
python3 -m unittest discover -s experiments/release_systems -t .
python3 -m experiments.release_systems.archive
```

全量新跑需[原系统工具环境](../stage77/README.md)，设置好 `PATH`、`XDL_ECP_ROOT` 和 `XDL_ICE_ROOT`。在两份相同交付包中选用同一个安装位置，指定其兄弟目录 `tree` 为冻结检出。系统重放之间可以并发，避免与独立性能计时重叠。下例按顺序执行，输出放在全新目录。

```sh
set -eu
kit="$PWD/target/v1/one"
work=$(mktemp -d)
for layer in fpga mcu npu scale stream projects
do
    set --
    if test "$layer" = projects
    then
        set -- --orc "$kit/jit/release/xdl"
    fi
    python3 -m experiments.release_systems "$layer" --src "$kit/tree" \
        --dist "$kit/dist" --out "$work" "$@"
done
python3 -m experiments.release_systems.archive --src "$kit/tree" --dist "$kit/dist" \
    --orc "$kit/jit/release/xdl" --work "$work" --archive "$work/evidence"
```

归档器先核对所有程序、发行清单、驱动版本、实际调用参数与原始结果。MCU 和 NPU 的命令行只将主机路径规范成 `kit/xdl`、本地文件名和 `projects`，另留两份原始结果文件摘要。四种 R8 视图和外设故障保留实际引脚轨迹与位流。长流采用固定输入、首差和完整轨迹摘要，开发程序的[首次实跑](stream-reference.json)只用于核对数据。正式重放时仍从独立卷积模型生成所有输入和预期，逐值检查整条轨迹。

# 90d　开发版工程遍历复测

## 采集前登记

[候选补丁](../stage90memory/project-units.patch)进入开发工具后，直接运行工作树内的编辑器和项目加载器，固定 `xdl_tools/project/manifest.py` 的 SHA-256 为 `52f6be23eb5110ebe22b297526b6a76d81027bd235fa5258b64635e3cd550d9d`。Rust 使用解包的 [RC2 静态程序](../stage83build/rc2/results.json)。开发工具及其采集结果单列，保留原始 [90d](../stage90memory/rc2/) 和 [90c](../stage90resident/rc2/) 记录。

1. 沿用 [90d 原采集器](../stage90memory/README.md)，`plain` 固定 CPU 4，`objects` 固定 CPU 5，两次独立服务各 4,040 轮。每轮一次未定义名字、一次严格比较、一次恢复，各核对完整通知，后两次各核对一个新进程的 9 拍解释执行。每 101 轮记录服务及常驻检查进程的私有页等。核对 41 个采样点、进程连续、原件和锁、诊断与执行摘要。要求计数组内每轮仍遍历 43 次，采样点没有旧文档、工作区或原遍历闭包。不做单独的 `flat` 替换，不更改 GC。以 `plain` 报告打开后、第 101 至 404 轮、之后和后半段的私有页变化。计数开销另列。无计时结果仅与历史同类记录分项对照。
2. 在独立计时窗口按 [90c 原协议](../stage90resident/README.md)运行两窗，固定 CPU 10、12，先后执行，第二窗逆序。每窗三种身份各 4 × 101 轮。保留首组完整运行，另验空闲 60 秒、唤醒、杀死本次服务专属检查进程后的失败和重建、同进程工程切换。未执行、失败、超时保留说明。两窗不与其他正式计时交叠。
3. 原样使用 [90c 复算](../stage90resident/review.py)。按窗及首末组报告首错、修复和切回执行的配对中位比、快过两份基线的轮数、噪声和 P95。任一项触及原停止线就列出该项。按服务合计第 404 轮相对第 101 轮私有页增长超过 10%、空闲新增 CPU 滴答或描述符增长均触发复核，两窗重复单列。另看 PSS 与常驻子进程。只比较同窗交错的两份逐请求基线和常驻模式，不能从前后两次采集中推断补丁加速比或改变默认值。

## 复测命令

在仓库根使用 Linux、Python 3.14.4、taskset、procfs、inotify、pidfd 与可执行的临时目录。用未占用的输出目录保留每次采集。短测仅验证行为，另用新目录。

```sh
compiler=target/p83build/one/dist/kit/xdl
out=target/new90active
taskset -c 4 python3 -m experiments.stage90memory.run plain --compiler "$compiler" --out "$out/memory"
taskset -c 5 python3 -m experiments.stage90memory.run objects --compiler "$compiler" --out "$out/memory"

# 为两窗单独安排计时时段
python3 -m experiments.stage90resident.run --compiler "$compiler" --out "$out/resident"
python3 -m experiments.stage90resident.review "$out/resident"
```

从根目录用 Python 3.11+ 离线复算，工作区无需可执行的 RC2。长程数据格式见 [90d 采集与复算](../stage90memory/README.md#采集与复算)，计时、进程和空闲字段见 [90c 复测](../stage90resident/README.md#从仓库根复核)。

```sh
python3 -m experiments.stage90active
python3 -m unittest discover -s experiments/stage90active -t .
# 用新采集的记录及同一份历史对照
python3 -m experiments.stage90active "$out"
```

复算分列 `historical_memory`、`memory`、`resident`。前两组保留服务和检查进程的 41 个私有页读数、两段增量、后半段范围和计数结果。双窗保留 [90c 判定](../stage90resident/review.py)的整窗、首组和末组统计，以及各服务和检查进程的驻留信息。

按 `91c4fac9` 的采集源码复跑。长程与双窗各自锁定原程序记录的 `sources` 摘要，按[采集器的规范化方式](../stage90resident/__init__.py)对所有键排序、紧凑 JSON 编码后取 SHA-256。两组复用的四个源码目录必须一致。旧版的 `flat` 记录和完整旧双窗即使独立复算能通过，也不能计入开发版。

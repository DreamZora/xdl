# 90b　两个系统的编辑器迁移复查

在 [Capture](../stage90reuse/README.md) 两窗完成后登记。固定相同的 RC2 实包及编辑器 `291db998`，用 [86a](../stage86edits/) 的 R6c 和 N4b 文件新建两个单包清单。两套设计各有 14、32 份 XDL 源文件和两份镜像，共用 Imm32 和启动程序首字。本次测量有意与 Capture 区分。每次编辑只需一次 V1 检查。即使编辑内复用也要每次启动进程，可以观察跨编辑复用的独立价值。

- 与 Capture 使用同一个客户端、四方交错次序、两窗逻辑 CPU 10 和 12、每窗每组各 101 轮，第二窗倒序并反转工程顺序。每个服务依次打开系统顶层、Imm32 和 CODE，不计打开。每轮各自引入未知变量、撤销、破坏 ROM 首字、撤销。必须逐次验证三个文档的版本、顺序及完整诊断，包括实际实例、主次位置及 URI。核对原件、运行程序、进程寿命与退出。中断或失败保留现场，样本不拼接。
- [沿用配对规则](../stage90reuse/README.md#停止线)，到收到并核对所有通知为止。同版噪声超过 1.10、任一项两窗收益不一致、反复 P95 超线均不能推荐为这两套系统的提速方式。S 与 A 每步都用一个进程，降幅不足不退回已单独验证的多包结论。取服务 VmHWM 和独立 GNU time 子进程峰值，沿用 1.10 风险线，和数仅作容量参考。后者单独重启服务执行全程，不参加计时。只对这两套单包工程作判断，不以复测修改通用默认。
- 错误及恢复由现有独立行为验证补充。LSP 只做编译诊断，不从成功的空数组推断电路正确。本次不计整机执行、RTL 导出或真实物理时序。两套系统的共用叶改动也不当作两项独立作答。

## 从仓库根运行

[四份实测记录](rc2/)使用 `ac545ff7`，Linux x86-64 和 Python 3.14.4，普通用户。完整重测需 CPU 10、12、GNU time、inotify 和可读的 procfs。输出必须指向新目录。两轮冒烟可用 `--rounds 2`，正式复算会拒绝短测。

```sh
python3 -m unittest discover -s experiments/stage90systems -t .
python3 -m experiments.stage90systems.review
python3 -m experiments.stage90systems.run --compiler target/p83build/one/dist/kit/xdl --out target/lsp-systems-new
python3 -m experiments.stage90systems.review target/lsp-systems-new
```

`ns` 是 P50 与最近秩 P95 的纳秒数。每套服务的 `peaks` 依次给出编辑器高水位、单个编译器子进程最高 RSS 和二者之和，单位 KiB。最后一项不代表它们在同一时刻驻留。每个持久进程最终退出码为 1，符合 V1 累积失败规则。所有报错和修复都必须另外逐条匹配。

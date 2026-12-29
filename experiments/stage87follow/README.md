# 87f　首错路径调整后的混合重放

## 采集前登记

[86e](../../docs/stage-86e.md#诊断路径)的未定义名字在 N4b 有小幅首错回退。[87e](../../docs/stage-87e.md)的长重放、首差和两行修复曾在同一程序通过。本轮在 86f 的新程序上复查原五组混合请求，同时保持大量未使用显式库键的峰值反例。长期换工程与内部命中计数按另组证据判断。

1. 固定 86f 选定的无插桩静态 B，绑定补丁、源码和程序身份。A 仍为实际 RC2 `d3f70c13`，R 为从另一目录重建的相同程序，LLVM 仍是原来的功能对照。两窗先编辑后混合仿真，核对 86f 末窗中实际的 A、R、B、构建记录和完成时间。默认程序、原包和旧试验记录保持原样。
2. [边界与峰值](../stage87paired/README.md#控制组与前置复核)单独执行。组合 96 步常驻和独立冷建，在 A、B 上共 384 份回复，另核对工程锁、参数覆盖遗漏 40 份和逻辑库绑定遗漏 14 份。0、64、1,024、8,192、32,768 个未使用显式库键，每组 A/B/R、B/R/A、R/A/B 三轮。构建、再建、换键、清空和仿真两行各记累计 VmHWM，25 项峰值均与各自 A、R 三轮最高值的较大者比较，增幅超过 5% 即风险。保留每个原始读数。控制行为或峰值不符合时不切换默认程序。
3. 沿用[原五组](../stage87mixed/README.md#样本与判据)和[87e 计时合同](../stage87paired/README.md#采集前登记)。在其他正式测量与本仓构建结束后单独安排一组窗口，启动前记录一分钟负载，严格小于 12 才能开始。启动后不得选择性重跑、删轮或换指标。保持计时外 307 条控制、激励字节、独立预期、运行顺序和观察范围，核对全部完整回复。
4. CPU 10、12 先后各 102 轮，五组均轮换顺序，各版本六种顺序各 17 次。每个新进程依次无激励构建、首次两行建计划、长重放、两行复用、第 1,025 行首差、两行修复、再次长重放，合计 3,060 个进程和 21,420 条计时回复。每项长重放逐轮 B/A − 1 中位数须低于 −median(|R/A − 1|)，改用 B/R − 1 中位数仍须小于零。20 项墙钟和 20 项 CPU 分开判断。每个位置按 102 次的第 97 个顺序值取墙钟 P95，另取最大累计 VmHWM。70 项尾部与 70 项峰值各与 A、R 较大者相比，任何一项增幅超过 5% 即风险。任何风险、未确认长项或行为差异都保留原判，不与历史收益合并。编辑、仿真、长期会话分别判定。

## 从仓库根复核

离线复算用 Python 3.14、完整归档和源码。加载的上一轮实测文件为 [87e 的两窗](../stage87paired/samples.json.gz)。计时样本分开判定，只核对两个版本之间相同的线路、输入、响应、控制和计时请求。当前 `build.sha256` 固定 86f 构建记录，`gate.json` 再绑定额外控制与 86f 末窗。更换编译器后需要单独登记新身份和新采集。

```sh
python3 -m experiments.stage87follow.report --controls-only
python3 -m experiments.stage87follow.report
python3 -m experiments.stage87follow.source
python3 -m unittest discover -s experiments/stage87follow -t .
python3 -m unittest discover -s experiments/stage87paired -t .
```

`report` 完整重建请求与预期，审计成功时输出原判。当前归档中 `trial_pass` 为假。`source` 是采集后的补充核对，只读仓库原始归档。它比较三个组名下首请求的源码、请求与回复摘要，单列两窗六项 P95 所在轮次与顺序，输出时间单位为 ns。各组和各窗保留各自的分布，补充核对不改判。

重新运行需要 Linux x86-64、可用的 CPU 10、12，静态程序和 LLVM 版应分别符合[交付记录](../stage83build/README.md)。以下名称依次为 RC2 实包 A、[87d 的独立重建](../stage87cold/README.md#从仓库根复核) R、86f 静态 B、原版 LLVM。建议把命令中的路径替换为此次从冻结输入重建的实际路径。用新目录，避免覆盖原始记录。

```sh
work="$PWD/target/87f-repeat"
mkdir "$work"
set -- target/p83build/one/dist/kit/xdl target/p87d/bounded/original \
       target/p86f/static/target/x86_64-unknown-linux-gnu/release/xdl \
       target/p83build/one/jit/release/xdl
python3 -m experiments.stage87follow "$@" --check --controls "$work/controls.json.gz"
python3 -m experiments.stage87follow.report --controls-only --controls "$work/controls.json.gz"
```

确认前置控制与大清单检查通过后，在其他计算和 86f 计时结束时预留本组两窗。实测用同一批 86f 编辑的第二份原始窗口。如自行重测编辑，两个命令都传入对应的新文件。正式采集会先复核 307 条计时外回复，随后两个窗连续运行，不删除离群样本。

```sh
edits=experiments/stage86first/results/cpu12.json.gz
python3 -m experiments.stage87follow "$@" --out "$work/windows" \
    --controls "$work/controls.json.gz" --edits "$edits"
python3 -m experiments.stage87follow.report "$work/windows" \
    --controls "$work/controls.json.gz" --edits "$edits"
```

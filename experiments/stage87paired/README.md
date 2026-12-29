# 87e　同一程序内组合工程增量与仿真复用

## 采集前登记

[86d](../../docs/stage-86d.md)在工程修改后复用未变子树的组合摘要。[87d](../../docs/stage-87d.md)对已读入且完全相同的工程减少重复构建，并加速短十进制整数解码。两项都接触最后一次成功的工程状态。即使分别通过独立试验，也要在同一程序中重新检查编辑与仿真。此次只叠加这两项，不带 88d 的映射改动。静态试验从 `4332b874` 新副本生成，使用格式化后的源码。程序与源码指纹取同批 86e 构建，正式计时前另行固定。默认程序、原候选和旧归档均不变。

- 与 88d 和 86e 的正式计时串行。等前置功能复核结束且有独立窗口再启动。启动前写入时间和 Linux 一分钟负载，要求负载严格小于 12。只允许一组，若准入未过保留未执行。开始后不因机器负载变化删除轮次。A 是 RC2 实包，R 是与实包逐字节相同的独立重建，B 是这次合并程序。三者均无插桩，LLVM 程序沿用原版，仅用于功能批界和拒绝后显式重试。
- 以[第二版 87d](../stage87cold/bounded/)全部五组为参照，复用[相同 V1 采集器与原判据](../stage87mixed/README.md#样本与判据)。输入、完整期望、计时外控制、请求次序和正确前缀不变。单独核对 307 条计时外回复，包括非法整数、转义重复键、位宽、跨批首差、恢复和显式引擎。程序身份仅允许 B 变化。在每个 1,024 行边界检查中区分原版 LLVM 的批界与解释器的逐行行为。
- CPU 10 后 CPU 12，各窗 102 轮，客户端与子进程同核。五组轮换顺序，三版本六种顺序各 17 轮。每个新进程依次执行源码构建、首次两行建计划、第一次长重放、两行复用、第 1,025 行首差、两行修复、再一次长重放。两窗共 3,060 个进程和 21,420 条计时回复。每条均与独立预期逐字节核对。
- 两次长请求、两窗和五组分别判断。20 项墙钟和 20 项子进程 CPU 各自要求逐轮 B/A − 1 的中位数小于 −median(|R/A − 1|)，改用 B/R − 1 的中位数须仍小于零。七个位置各查墙钟 P95（102 次取第 97 个值）和累计 VmHWM 最高值。任何一项相对较大基线增加超过 5% 即风险，共 70 项 P95 与 70 项峰值。无响应或功能不一致、前置失败、长项未确证、出现任何风险时，都不替换默认程序。不将上次各自最好的结果合并，不将短请求回退与长重放收益抵消。

### 控制组与前置复核

在正式窗口之外先用同一 B 和 A 复核 [87d 的 96 步](../../docs/stage-87edges.md)常驻与冷建、锁、20 个参数请求，以及 [5 档各 5 个位置](../stage87cold/README.md#补充内存反例登记)的库映射峰值。仍用三轮顺序和原来 5% 的峰值风险线，保留原始 VmHWM 与非单调位置。另沿用交叉双库的同一批文件，分别遗漏左键、右键和两键。不得从上一请求恢复遗漏绑定。每次都应拒绝且不产生轨迹，重新指定完整映射后恢复原行为和命中。缺键诊断与原版逐字节相同。输入与回复必须和独立判据一致。前置功能或额外峰值反例未过，则该次试验不能采纳。

按[共同构建](../stage86session/README.md)核对合并补丁与静态程序摘要。交叉检查 86e 最后一窗使用同一份程序且早于本次启动记录，编辑与仿真各自保留结论。任何一方未达到判据时不切换默认实现。

## 从仓库根复测

使用 Python 3.14、Linux x86-64、[86e 的静态试验](../stage86session/README.md)、[83 的实包与 LLVM 版](../stage83build/README.md)及 [87d 独立重建](../stage87cold/README.md#从仓库根复核)。`build.sha256` 绑定同一批 86e 的构建记录。A 与 R 来自不同构建目录，摘要相同。新结果须另建目录。先做不计时的工程边界与额外峰值，再查计时外 307 条混合重放控制。

```sh
work="$PWD/target/87e-repeat"
mkdir "$work"
set -- target/p83build/one/dist/kit/xdl target/p87d/bounded/original \
       target/p86e/static/target/x86_64-unknown-linux-gnu/release/xdl \
       target/p83build/one/jit/release/xdl
python3 -m experiments.stage87paired.controls "$work/controls.json.gz" --programs "$@"
python3 -m experiments.stage87paired "$@" --check
```

确认同一静态程序已跑完两组编辑窗口后另行安排正式计时。使用原 86e 归档时可省略 `--edits`。两份记录都要绑定同一个原始第二窗文件。采集器先检查顺序及控制记录，重新做 307 条计时外控制，然后依次采集 CPU 10 和 12 的完整混合请求。

```sh
edits=experiments/stage86session/results/cpu12.json.gz
python3 -m experiments.stage87paired "$@" --out "$work/windows" \
    --controls "$work/controls.json.gz" --edits "$edits"
python3 -m experiments.stage87paired.report "$work/windows" \
    --controls "$work/controls.json.gz" --edits "$edits"
```

归档的完整离线复算无需运行编译器，须保留 86e 两窗中的第二份原始记录、87d 原始混合窗口及历次错误对照。报告的 `extra_peaks` 对应额外的 25 项显式库键峰值，`decision` 仅判本组七个位置的 70 项尾部、70 项峰值和两组各 20 项长请求。编辑复用结论须另看 86e。

```sh
python3 -m experiments.stage87paired.controls
python3 -m experiments.stage87paired.report
python3 -m unittest discover -s experiments/stage87paired -t .
python3 -m unittest discover -s experiments/stage87cold -t .
```

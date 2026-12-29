# 88d 生成与回放的独立验收

## 采集前登记

两份静态程序使用 [RC2](../../docs/stage-83.md) 的相同配置，A 应与解包的 RC2 逐字节一致，B 为叠加 88b 核验与 88d 分段生成的隔离版。记录两份实际程序摘要，在回放前后核对身份。新目录使用同一相对路径清单，禁止读写对方产物。

1. 固定 [88c 硬件组](../../docs/stage-88equiv.md)的三套输入。独立导出双 RTL、两级 RTLIL、两种映射、IR、Timing IR，共 24 对文件。A、B 逐字节比较，各自用真实文件完成两种映射核验。把摘要与旧归档交叉核对。
2. 本轮直接用 B 构造硬件并运行四格式综合前后 24 条完整回放。逐项检查 [R6c pipe/race](../r6c/hardware/)、[N4b irq](../n4b/hardware/)、[R8 handoff](../r8/hardware/) 的原始合同。R8 的时间与峰值受共享环境影响，只核对字段类型和完整性，其他结果与历史逐项对照。再次回读 B 的源位置、存储字、物理复位与路径，注入 R6c、N4b 两种 RTL 的等宽错接和 R8 两种外部故障。任何首差漂移均停止。
3. 追加定向的生成检查，覆盖空表、带镜像 RAM、转义路径和两种注释设置。比较 CLI 标准输出、文件以及两种会话里的 netmap。核对键唯一、顺序、缩进与末尾换行。输出目的地与输入冲突、无法创建、写入失败和不可导出时，比较首错、退出值与输入原件。失败后须能再次生成。
4. 交付时间、独立峰值与核验端恶意旧表由其他实验独立复核。本组不作速度、物理时序或正式发布判断。

## 从仓库根复测

准备 Linux、带镜像生成工具的 [74 环境](../stage74/README.md)、Python 3.14、GNU time、Icarus 12.0、Yosys 0.52 和可用于模拟写满的 `/dev/full`。按[隔离构建](../stage88generate/)准备两份静态程序，`build` 指向新建的构建根目录。`work` 须为全新目录。硬件任务和独立导出之间没有共用文件，可先后执行，也可避开计时窗口并行执行。

```sh
set -eu
work=target/check-88d
mkdir "$work"
ulimit -s 131072
a="$build/A/target/x86_64-unknown-linux-gnu/release/xdl"
b="$build/B/target/x86_64-unknown-linux-gnu/release/xdl"
python3 -m experiments.stage88equivd.emit "$a" "$b" "$work"
python3 -m experiments.r6c.hardware --compiler "$b" --core pipe --profile race \
    --jobs 4 --json "$work/r6c.json"
python3 -m experiments.n4b.hardware --compiler "$b" --profile irq \
    --jobs 4 --json "$work/n4b.json"
python3 -m experiments.r8.hardware --compiler "$b" --jobs 8 --json "$work/r8.json"
python3 -m experiments.r8.hardware.faults --compiler "$b" --json "$work/faults.json"
python3 -m experiments.stage88equivd "$work" "$work/results.json.gz"
python3 -m experiments.stage88equivd.review "$work/results.json.gz"
```

[离线检查](review.py)核对三份来源。第一份是 [88c](../stage88equiv/) 重新核实过的 RC2 参考结果。第二份是 [88d 交付观察](../stage88generate/) 中两程序的身份、三工程的输入和 18 份交付件。第三份是 [RC2 小例](reference.json)，在候选产生前按 [edges.py](edges.py) 的 `check` 从实包采集两遍并核对一致。离线检查不能替代从源文件重新读取坐标和运行硬件工具。

```sh
python3 -m experiments.stage88equivd.review
python3 -m unittest discover -s experiments/stage88equivd -t .
```

# 88e 严格解码后的独立硬件验收

## 采集前登记

以 [88d 真实回放](../../docs/stage-88equivd.md) 的静态 B 为此次 A。B 在相同基础上仅增加 [88e 补丁](../stage88verify/verify.patch)。两版独立展开相同的 R6c、N4b、R8，用同样的源、镜像、相对路径和默认设置。

- 先比对 24 对输出、18 对实际交付件、两种核验回执和轨迹使用的文件摘要。重新回读 B 的坐标和四种实体，复查 RAM 字序、物理复位、两类会话和输出失败。复用 88d 的正确硬件记录须同一文件逐字节吻合，单列历史与实际执行。
- 增加实体文件错误与映射错误并存的定向检查，固定错误次序，核对 A、B 的退出值、标准输出和完整错误。每次故障前后验证同一份有效映射。输入形状、深度与数值覆盖由 88e 主实验独立验收。
- 正式计时外另行安排 B 三套工程的综合前后 24 次回放与 6 个故障。按原夹具查所有观测、结构与首差，剔除未配对耗时和峰值。本组不判定性能或物理时序。

## 硬件计数口径

导出开始后决定把完整硬件复跑改为按证据触发。若源差异仅影响核验，且 24 对输出与旧档一致，沿用相同字节的 [88d 已执行回放](../../docs/stage-88equivd.md#候选程序的四格式回放)与 6 个故障。任何实物、输入、坐标或生成路径变化均须重新验收。此次新增回放次数不得计入旧证据。将剩余验证重点放到组合错误和核验边界。

## 定向核验登记

先用一个三位按位异或工程在原程序上探查报错边界。该工程字级包含一行单元和一行导线，门级三行单元、四行导线。确定反例后按两份程序、同一有效输入执行以下新矩阵。

1. 依次只改每行 6 个语义字段之一，保留原字段类型和其他内容。9 行共 54 次变动。检查行号、单元类型和输出、导线两端及源区间的每个坐标。分别给四份正确实体和四份错件，必须先拒绝映射。
2. 保持总数与全部行内容不变，交换同类表内任意两项的名称归属。不同层次用不同定义。若有空表，再把真实行移到错误定义。须拒绝所有实际不同的表。键、行与定义逐层逆序且内容不变须通过。
3. 遍历双 RTL 和两级 RTLIL 的 15 个非空损坏子集，以命令行正序和反序分别运行。含错文件中按目标键序取第一个，独立计算首差行、列与实际字节。混合错误时，语法和旧表应先于实体错误。每回合验证恢复后的原输入。

## 从仓库根复测

准备 Linux、能使用 `/dev/full` 的文件系统、Python 3.14、[系统工程环境](../stage74/README.md)和[两份静态构建](../stage88verify/)。`build` 是该实验已建好的 `A`、`B` 两棵程序源码树的上层目录。使用新工作目录，避开正式计时窗口。两份程序必须和已归档的源码、可执行文件摘要都一致。

```sh
set -eu
work=target/check-88e
mkdir "$work"
ulimit -s 131072
a="$build/A/target/x86_64-unknown-linux-gnu/release/xdl"
b="$build/B/target/x86_64-unknown-linux-gnu/release/xdl"
python3 -m experiments.stage88equive.emit "$a" "$b" "$work"
python3 -m experiments.stage88equive "$build" "$work" "$work/results.json.gz"
python3 -m experiments.stage88equive.review "$work/results.json.gz"
```

`emit` 会把两次独立导出的实物留在 `$work/exports` 供复查。第二步用四种实体的小例实际调用两份程序。每次改动前、改动时和还原后都另起进程，退出码、标准输出和错误必须完整相同。每个错误的预期由 [matrix.py](matrix.py) 生成。两份程序结果相等后存一次。离线检查对照[新存档](results.json.gz)、[旧硬件回放](../stage88equivd/results.json.gz)和[独立交付](../stage88verify/results/controls.json.gz)，重建所有单项改动与判断，不需要上述构建树。

```sh
python3 -m experiments.stage88equive.review
python3 -m unittest discover -s experiments/stage88equive -t .
```

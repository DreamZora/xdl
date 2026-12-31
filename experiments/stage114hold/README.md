# 三维库位和测温读出验收

[任务预登记](../engineering/README.md)为 `9985029e`。两道题的输入、负例和预期在 2026-12-29 15:37:05 UTC 封存。配对题最初的输入名 `channel` 与基线关键字冲突，两份模板在封存前一起改为 `lane`。候选 `00059946` 于 15:42:06 UTC 冻结后才验证新语法。题目、独立参考与首稿在 `3ec97c93` 揭示。后续重跑属于回归。

- 第三轮：对比[显式选字](inventory/plain/locator.xum)和[数组索引](inventory/array/locator.xum)。顶层是 `inventory.xum`，通过 `--lib` 指定各自的 `locator.xum`。五个故障只改内存快照，冷构建和已经验过原程序的热会话须给出相同首错。撤回后重新核对产物和全部结果。
- 第四轮：两个新会话先后收到[任务](edit/TASK.md)、[起始源码](edit/inspect.xum)、[共同规则](edit/common.md)和各自写法（先[数组](edit/array.md)，后[位串](edit/plain.md)）。只允许修改一份源码；不能自行编译、查看其他材料或求助。组织方检查每份首稿的 `--emit ir`，编译失败才提供公开诊断。每人限 15 分钟、最多两次修订，隐藏结果不反馈。两份均一次编译通过后收卷。
- [输入生成器与预期](oracle.py)和[归档结果](results.json)不依赖第三方 Python 库。按实现和输出路径分别检查，不累加重复的输入。成功设计都核对 V1 两次回放、四种硬件文本与来源映射、独立引脚预期和综合成本。

从仓库根使用当前候选执行，需 Python 3.11+、Icarus、vvp、Yosys。去掉 `--verify` 输出本次 JSON。

```sh
cargo build --locked --release --bin xumi
python3 -B -m experiments.stage114hold target/release/xumi --verify
```

[逐项验收](../../docs/stage-114-hold.md)说明哪些错误发生在静态接线，哪些仍需逐个坐标执行。

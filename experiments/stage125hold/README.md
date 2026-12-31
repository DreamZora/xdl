# 独立工程：分区货架与报告记录

从仓库根使用含第 125 阶段能力的 `xumi` 运行[报告记录首稿](answers/typed/1/report.xdl)。仅需程序、两份源码和四拍向量：

```sh
d=experiments/stage125hold
xumi=target/release/xumi
"$xumi" "$d/answers/typed/1/report.xdl" --lib "$d/answers/typed/1/save.xdl" --sim "$d/short.jsonl"
```

第 2 拍收下 96（标签 1、故障 1、值 0）。第 3 拍下游阻塞，仍显示 96。第 4 拍交付 96 的同沿换入 32；新记录的标签为 0，尽管故障位置位，告警仍应撤回。[位串首稿](answers/bits/1/report.xdl)把上面两处 `typed` 换成 `bits` 即可试用。静态 ORC 程序可加 `--engine orc`。

## 复测全部独立判据

[登记](../stage125/README.md)为 `2ae125e2`。两项任务、[验收边界](spec.md)、[整数预期和故障点](oracle.py)、模板及保留设计在 2026-12-29 16:28:48 UTC 封存。方向接口实现冻结于 `a1d354ef`（16:32:54 UTC），收到可执行程序后才做第三轮迁移和第四轮发题。`54bc33ef` 揭示原始输入和答案。它们只可作回归，不能重复计为新作答。

第四轮先发具名、再发位串；两个独立新会话分别只读[共同任务](edit/TASK.md)和本臂两份起始源码。只允许提交两份 Xumi，先查 `--emit ir` 编译结果，只有编译失败才允许再修正两次，编译成功即收卷。两臂均使用默认模型设置，15 分钟上限；[计时](timing.json)从发题前至最后一份作答文件写完，包含派发开销，不含隐藏检查。模型修订、token 消耗不可观察。

仅开发端完整计分需 Python 3.11+、Icarus、vvp 和 Yosys。四种输出验收工具重用仓库[综合回放](../constant_math/hold/hardware.py)。用默认程序运行；若已有静态 ORC 程序，可在命令末尾的重定向前加 `--orc 路径`，要求每份成功工程的全部输入另由 ORC 回放，不改变计分表：

```sh
python3 -B -m experiments.stage125hold target/release/xumi > target/hold125.json
cmp experiments/stage125hold/results.json target/hold125.json
```

[报告](../../docs/stage-125-hold.md)解释观察范围。首个同步高复位沿后开始核对，之后每拍检查沿前和沿后。仅测已知引脚，不把同型来源互换或外部字段解释错误当作静态可判问题。

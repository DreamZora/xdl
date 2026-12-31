# 79d　工程验收结束后的独立复测

[79a](../stage79a/README.md)与[事件和编辑](../stage79events/README.md)原始记录都保留。第 82 阶段两份硬件工程主验证后，主机负载回落，另起一次独立复测。此次固定先跑双时钟和编辑两窗口，结束后再跑交付两窗口。期间本任务不并行构建。沿用原程序、原探针、判据和报告逻辑。不得跨批拼接两个有利窗口。预检不通过、计时期间出现同核干扰或缺报时仍保留原始资料。峰值受[79c 执行前驻留集](../../docs/stage-79c.md#另测内存)影响，只用作上界。

复算用 `python3 -m experiments.stage79d` 与 `python3 -m unittest discover -s experiments/stage79d -t .`。交付输入与程序身份按本地 Git 修订 `343c50a0` 中的 79a 首窗核对，事件对照沿用 `d41774d3` 的记录。

重测先按[事件脚本](../stage79events/README.md)写两份压缩样本至新目录下的 `events`，再按[交付脚本](../stage79a/README.md)写至 `output`，每份交付原始 JSON 用 `gzip -n` 压缩后保留。调用 `experiments.stage79d.collect(Path(新目录))` 查看汇总。全组一起重算，原窗口不覆盖。

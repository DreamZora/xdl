# 79c　映射文件校验的边界输入

[基线](../README.md#重建与复核)和试验程序都读取 Git 修订 `164811ae` 的 [Blink](https://github.com/DreamZora/xumi/blob/164811ae6cbbae742a95b306e83bb3e6a7b2fc3e6dee9e52eed8567b61d7bba7/examples/blink/next.xdl)。映射含源码位置，复测与离线检查均需本地保留该提交。

将输入写入临时目录的 `B.xdl`，分别以 8 和 2 的 130 次方作为 CLK_HZ。两个程序各自编译并比较实际 map、netmap 和支持的目标文件字节。随后逐案在同一目录写入相同输入，比较两份程序的退出值、原始标准输出和原始诊断，另验独立的成功对象、失败原因、首个被拒绝的字段或选项。

- 原始及键重排、转义和空白等价的输入必须成功。重复键即使末值正确也应拒绝。数值、伪装对象、超深嵌套、无效转义、截断、尾部多余内容和参数变化分开验收。
- 选项冲突、无效 JSON、映射过期、实体文件不符同时存在时，检查先报告哪一项。保留旧程序对保留键及深度边界的实际限制。兼容性与语法正确性分开，不能用两次相同输出推断解析器普遍正确。
- 程序异常、测试缺失、诊断差异或独立预期不符均不通过。只采集功能结果，不参与计时。

## 复核

两次完整运行分别用基线自对照和基线与试验版对照。每次比较 8 个生成文件及 86 条校验响应。map 与 netmap 各有 4 个预期成功和 39 个预期拒绝。所有退出状态、标准输出和标准错误逐字节相同。两次完整 JSON 归档只有第二个程序的摘要不同。[压缩记录](results.json.gz)保存异版对照，离线测试另对照同版原始报告摘要。

```sh
python3 -m unittest discover -s experiments/stage79c/edge -t .
work=$(mktemp -d)
python3 -m experiments.stage79c.edge --base target/p79b/base --trial target/p79b/base --out "$work/base.json"
python3 -m experiments.stage79c.edge --base target/p79b/base --trial target/p79b/trial --out "$work/trial.json"
gzip -dc experiments/stage79c/edge/results.json.gz | cmp - "$work/trial.json"
```

原解析器仍有两个细节。128 层空容器会进入映射内容检查，第 128 层再含标量则触发递归限制。对象首键为 `$serde_json::private::RawValue` 时，即使 JSON 语法正确，也报不支持这种嵌套。真实的 `$serde_json::private::Number` 键不能把对象伪装成零。此处验证现有行为的兼容性，未改变这些边界。

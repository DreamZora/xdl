# 第 174 阶段：检查每一次输出，只交付需要的结果

[R8](../examples/r8/README.md) 的固件第 9,578 个事件就置位 `done`，最后一帧串口却在第 11,386 个事件才开始。只想知道整个启动过程是否正确时，选择简短回执：

```sh
xumi project examples/r8/system.toml --events --summary
```

核对 `status=passed`、`events=checked=12485` 和 `after_values=74910`。最后一个数字是每行六个沿后端口值的总数，不是发生变化的端口数。对同一组输入，去掉 `--summary` 可得到原工程报告，按单元和测试查看轨迹摘要。需要每拍的值时仍用文件入口的 `--sim` 或 `--events`，例如：

```sh
xumi examples/blink/compare/Blink.xum -P CLK_HZ=12 --sim examples/blink/cycle.jsonl
```

## 哪些检查不同

- 工程要求每行都有完整的 `expect`，并检查每一个已给出的 `before`。仅有沿前预期不增加 `checked`。执行过程中先遇到行为失配时，先报该处，不用后来坏行或整批计数错误覆盖它。每项测试都从自己的初态开始。
- `assist --review` 可在部分行省略 `expect`。每个实际运行的测试至少一行需要有沿后预期；未附期望的输入仍会推进硬件。精简上下文模式在首次查询中可以报告原设计的首差，查询成功不表示草稿已经通过。
- 普通 JSONL、V1 和原工程回执沿用各自格式。输入校验、声明顺序的首个失配、沿前与沿后、未知值和故障前缀均来自同一套[流式回放](../src/vectors.rs)。不需要轨迹时，检查接收端不为成功观察逐行生成 JSON。

## 旧摘要如何保持一致

[原工程入口](../src/commands/project/build.rs)在完整模式保留原五种硬件产物和摘要。测试轨迹的 SHA-256 覆盖带缩进的 JSON 数组，含有序端口、实际观测、摘要末行和最终换行；它不是直接输出的 JSONL 的摘要。

[工程摘要接收端](../src/vectors/receipt.rs)将每个已核对的观察值通过借用视图写入同一个数组序列化器，逐块更新摘要。规范化只涉及固定 ASCII 键、合法引脚名、任意精度非负整数或 `null`。输入中的路径和诊断不进入该数组。仿真失败时不发布未完成摘要。输出不会再保留完整字节串及整批 JSON 对象树；工程快照仍持有输入原文，不能据此把整个进程的内存描述为常数。

[复跑方法及预登记](../experiments/stage174/README.md) · [独立观察与错误优先级](../tests/stream_check.rs) · [配对计时口径](../experiments/stage174/performance.md)

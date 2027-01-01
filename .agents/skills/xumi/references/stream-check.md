# 工程自检：简短回执与逐拍输出

在技能根执行。将 `x` 指向工程指定的 `xumi`：

```sh
"$x" project assets/lanes/xumi.toml --config direct --summary
"$x" assets/lanes/lanes.xum --sim assets/lanes/test.jsonl
```

第一条只检查该配置。应有 `status="passed"`、`samples=3`、`checked=3`、`after_values=3`，不交付 RTL。第二条显示三次沿后值 `q=228,196,0`。原工程报告用去掉 `--summary` 的第一条命令；旧版本不认识新选项时也用原命令。显式多钟测试为工程加 `--events` 并逐行提供全部时钟电平。

工程要求每行有完整 `expect`。漏一行时补上独立预期，不要删除该次驱动，也不要把 `before` 当作 `expect`。出错先读 `diagnostic.event` 的序号、相位、端口、期望与实际值；保留原输入，恢复后重验整项。审阅计划允许部分行无预期，但每个执行的测试至少须有一个 `expect`。

# 下降沿采样去抖

输入须已同步。只有 `sample=1` 的下降沿才计入窗口；连续 N 次采样一致才改变输出。
电路保留 N−1 个历史位和 1 个输出位，要求 N ≥ 2。`rst_n=0` 在下降沿清零，优先于采样使能。

```sh
xumi project examples/stage62history/xumi.toml --matrix --events
```

[默认三次](short.jsonl)的第 8、10 行采到高电平，第 12 行暂停，第 14 行才置位。
[六次](long.jsonl)用相同规则检查更长的窗口。

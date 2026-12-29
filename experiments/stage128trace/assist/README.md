# 交换两个同宽输出

在此目录将 `xdl` 指向本次构建的绝对路径。先确认当前目录没有同名的报告和故障包。

```sh
"$xdl" assist top.xdl --sim vectors.jsonl --capture fail.bundle > baseline.json  # 1
"$xdl" --replay-bundle fail.bundle                                              # 0
"$xdl" assist top.xdl --sim vectors.jsonl --baseline baseline.json --replace top.xdl=partial.xdl  # 1
"$xdl" assist top.xdl --sim vectors.jsonl --baseline baseline.json --replace top.xdl=fix.xdl      # 0
```

预期 `left=a`、`right=b`。第 1 拍两个输入一样，交换不改变结果；第 2 拍起每拍两个输出都错，共 6 处。第 2 拍 `left` 期望 2、实得 6，只差第 2 位。`partial.xdl` 修好 `left`，却令第 1 拍的 `right` 从正确变成错误；原差异消除 4 处、保留 2 处、新增 1 处。只有 `fix.xdl` 的 8 次观测都与预期相符。

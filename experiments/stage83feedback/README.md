# 第 83 阶段反馈索引

在仓库根运行以下命令。只需 Python 3.10+ 标准库。

```sh
python3 -m experiments.stage83feedback
python3 -m unittest discover -s experiments/stage83feedback -t .
```

第一条以 JSON 输出[复核索引](../../docs/feedback-83.md)。`history` 取前次处理，`stage` 为第 78 或 82 阶段移交时指定的下一责任阶段，`groups` 列出此次须查阅的所有验收组。组名对应 `experiments/stage83` 后的目录名。`criterion` 说明判错依据和限制，`reopen` 说明扩大验证的条件。分工变化须同时更新文档和反向索引。

第二条验证历史决定、编号、责任阶段及证据归属，故意删除、重复或错换反馈复核组须报错。索引只表明要核对哪些资料。程序身份、是否实际执行、首差、硬件代价和未覆盖配置须另查各组记录。

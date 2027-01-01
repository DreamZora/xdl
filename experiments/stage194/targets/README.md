# 从公开上游复核三份器件输入

在 GitHub Actions 的干净 Xumi 检出中，从根目录执行：

```sh
run=$(mktemp -d)
python3 -B -m experiments.stage194.targets --report "$run/targets.json"
```

需要 Git、curl、Python 3.10+ 标准库（含 lzma），以及到 `raw.githubusercontent.com` 的 HTTPS 访问。脚本按[预登记](plan.md)中的完整提交号读指定文件，不读上游分支，不运行下载的源码。无需 EDA、账户或板卡。报告用新路径，不能覆盖。

- 查看报告中每个目标的 `inputs`、`rejected` 与 `sample`。位位置按 X-Ray 的（帧地址、字、位、写值）或 Mistral 的（CRAM x、y）分开记录。时序空值保留为缺项。
- `input_check=pass` 只表示抽查与预登记一致，包括预期的资料缺口。某项失败时记下首差，继续核对其他目标，整次退出非零。取数失败应恢复对同一提交的访问后另存报告，不切换上游版本。收录时把原报告放入 `experiments/stage194/evidence/<运行标识>/`。
- 这是开发验收入口。不能拿报告制包，也不在 `xumi implement` 中调用。后续原生迁移和独立回放所缺的资料见[逐料号核对](../../../docs/stage-194-targets.md)。

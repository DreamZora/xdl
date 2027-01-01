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

## 单独编制 XC7 两瓦片子图

`xc7-window/` 只有[具名器件数据](xc7-window/device.toml)，从[固定 X-Ray DB](xc7-plan.md)的 CLBLL_L、INT_L 提取。用本轮 Actions 构建的单个程序，直接把目录交给通用制包入口。第四步才使用上述 Python 和联网环境，比对**编制后的站点和开关图**。

```sh
run=$(mktemp -d)
d=experiments/stage194/targets/xc7-window
xumi device check "$d"
xumi device compile "$d" --out "$run/packed"
xumi device check "$run/packed"
python3 -B -m experiments.stage194.targets.xc7_window \
  --compiled "$run/packed/device.pir.json" --report "$run/xc7-window.json"
```

预期 8 个 O6 单元，112 根线，56 条固定边，48 条可编程边。核验端按原表逐项定位 512 个真值位和 240 个开关写入，保留第一处错位、反写与断路，复查未损坏的图。`src_to_dst_delay_raw` 只记录上游 INT 边的原始数组。子图不包含 pad；`recipe` 只用于按位序存储这 128 字节的内部观察窗，未请求校验字段。窗中未描述的位没有器件默认值依据。不能把它用于板级实现、时序签核或编程。

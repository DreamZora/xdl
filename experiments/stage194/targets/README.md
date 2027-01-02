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

历史预登记使用原工作树的提交号。[XC7 登记](xc7-plan.md)的 `aa5da2dc` 对应合入版 [`f5b103f5`](https://github.com/DreamZora/xumi/commit/f5b103f584ab7e31a0a30bd746ad09567a3a41c46ec554f24d9a0d0c38ada128)（同一份 [targets.json](../evidence/actions-53167709465/targets.json)）；[Cyclone V 登记](cv-plan.md)的 `3415db19` 对应 [`2edc30af`](https://github.com/DreamZora/xumi/commit/2edc30af90cb9cba744761813b45802bcb8f1f0ac4effc97a5cf4b6e8fda241f)（同一份 [xc7-window.json](../evidence/actions-53170740429/xc7-window.json)）。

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

第二版观察窗追加[配额与共线检查](xc7-quota-plan.md)，手动 CI 选 `validation=pir`。在 `profile-replay/xc7-window.json` 查 `capacity` 下的网格位置、型号配额和实际申请；`clock_nodes` 分列相邻瓦片、时钟入口和仍缺的开关依据。两份输出都不表示整器件已布通。另查同一作业中 [`fabric_xc7_quota`](../../../tests/fabric_xc7_quota.rs) 的原生联合搜索结果；该用例按剩余配额 2 → 1 → 2 检查八解、拒绝与恢复。

## 单独编制 Cyclone V 时钟子图

复验[外围时钟选择与区域分配](../../../docs/stage-194-cv-periphery.md)时，手动选择 `validation=pir`，在同次运行里依次生成 `cv-window.json`、`cv-bank/`、`cv-transport/`、`cv-periphery/`。分别检查选源和驱动后的数字电平，未确认的驱动极性不计入通过。

按[预登记](cv-plan.md)，这次从 [Mistral sx120f 资料](https://github.com/Ravenslofty/mistral/tree/665cb3c249458018d34f9edac6fdccd43fe797c4/data)取扇区选择、两级缓冲和两条水平时钟；[纯数据](cv-window/device.toml)保留上游 BSD-3-Clause 声明。由原生程序直接编制，再交给联网检查端，环境与上例相同。

```sh
run=$(mktemp -d)
d=experiments/stage194/targets/cv-window
xumi device check "$d"
xumi device compile "$d" --out "$run/packed"
xumi device check "$run/packed"
python3 -B -m experiments.stage194.targets.cv_window \
  --compiled "$run/packed/device.pir.json" --report "$run/cv-window.json"
```

预期 37 根导线、2 个缓冲和 58 条有向边。按 32 个 CRAM 坐标建立四个互不重叠的选择字段，逐字段穷举 `2×32 + 2×2,048 = 4,160` 个码。检查端须识别错误压缩空槽、丢反相、默认导通；恢复后逐一核对 12 条从扇区源输出到水平钟输出的局部路径。其他 23 个 SCLKB2 信号只提供水平选择的边界输入。四字节只表示内部观察字，不是 RBF 传输或 PLL、时钟时序的实测。

# 两个区域同时互报告警

[南北两端](peer_alarm.xum)只在使能且未确认时报告对端异常。南端状态为 9、北端状态为 21，打开两端使能、关闭确认。把南端正常值从 9 改成 41 后，应只有北侧报警。

从仓库根运行，输出目录均须未占用：

```sh
d=experiments/stage194/targets/xc7-link
xumi implement "$d/peer_alarm.xum" --pins "$d/pins.json" --device-data "$d" --seed 1 --out original
xumi device compile "$d" --out link-pack
xumi implement "$d/peer_alarm.xum" -P SOUTH_OK=41 --pins "$d/pins.json" --device-data link-pack --seed 1 --out edited
```

[设备描述](device.toml)用同一块瓦片模板展开两组 LUT，以两条方向不同的固定线跨越 BRKH_INT。端口均在芯片内部，每份 `image.bit` 是两段各含 36 帧数据和 2 帧填充的观察结果。**不是可下载的器件位流。** [参照资料、帧坐标、故障预期](../xc7-link-plan.md)。

独立读回在 GitHub Actions 手动选 `validation=pir`。按[局部窗口命令](../xc7-transfer/README.md)传入 `--xumi` 后默认也运行本项，添加 `--local-only` 则只重跑原窗口。读回端用 Linux、Python 3.11+、bubblewrap、ldd、curl，独立拉取公开器件表。制包、仿真和镜像交付的隔离进程均无法访问参考脚本或工具。看附件 `profile-replay/xc7-window.json` 的 `cross_region` 与 `xc7-link/` 下的命令、输入和输出。

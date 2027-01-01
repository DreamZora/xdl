# RAMB18E1：改一位初值，保留整条地址级联

[共享地址的单口电路](line_store.xum)在上升沿读或写。写入时保持读输出。18 位中每九位的最后一位走 DIP/DOP，不自动计算校验。把第 1023 行从 `30000` 改成 `10000`，只应改 RAM 段最后一帧的字 17 位 31 和 ECC。

在仓库根执行，输出目录应未占用：

```sh
d=experiments/stage194/targets/xc7-storage
xumi device compile "$d" --out ram-pack
xumi implement "$d/line_store.xum" --device-data ram-pack \
    --pins "$d/pins.json" --image "DATA=$d/sparse.hex" --seed 1 --out ram-image
```

[引脚文件](pins.json)把十个地址位全部接到上邻瓦片 BRAM_L_X6Y10。只改各 `addr[i]` 的来源为同列 Y0 或 Y5，可切到下邻或本地。其他观察点在 Y5 的 RAMB18_X0Y3，写使能取整字同时写的边界条件。[设备声明](device.toml)的 18,432 个初值偏移按行排列，观察的是[两段帧和已知模式](../xc7-storage-plan.md)，**不是整片配置**。

GitHub Actions 手动选择 `validation=pir`。用[XC7 窗口入口](../xc7-transfer/README.md)传入 `--xumi`，读回端独立取得 X-Ray 公开表；不把参考程序或其他执行工具传进隔离环境。在附件 `profile-replay/xc7-window.json` 的 `storage` 查各项结果，`xc7-storage/` 保留输入、命令和输出。历史两瓦片实验可单用 `--local-only`。

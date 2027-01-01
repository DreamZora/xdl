# 检查 EG4 的 PFB 逻辑选择

从仓库根使用本轮构建的单个 `xumi`。[纯数据](pfb/device.toml)只描述单个 PFB 的组合功能与互斥关系。它没有封装端口、物理位地址、开关或时序，不能交付给开发板。

```sh
x=target/release/xumi
d=experiments/stage194/eg4public/pfb
run=$(mktemp -d)
"$x" device check "$d"
"$x" device compile "$d" --out "$run/packed"
"$x" device check "$run/packed"
"$x" device inspect "$run/packed" --site M01 --bit 32 --bit 128
```

位 32 是 M1 的第 0 行与 M01 的第 32 行；位 128 是 L3 的第 0 行与 L23 的第 64 行。它们是逻辑 INIT 表中的观察编号，两个可能的占用者彼此互斥。

## 在 Actions 独立核对

下面一条命令包含上述检查、编制和按位查询，另需 Git、curl、Python 3.10+ 标准库与到 `raw.githubusercontent.com` 的 HTTPS。只读取[固定修订](plan.md)的公开位置图、型号表及 Verilog 模型文本，不执行下载内容。报告路径必须是新文件。

```sh
python3 -B -m experiments.stage194.eg4public target/release/xumi \
  --report "$RUNNER_TEMP/eg4-public.json"
```

核对报告的 `reference`、`truth`、`occupancy`、`rejected` 和 `board_rejected`。预期 6 个模式实例、384 个逻辑行、64 组选择中有 25 组资源相容。还要看到同封装误选、错位置、交换地址、反写、漏占及实际 YADAN 约束误用的拒绝。完整判据和缺口见[公开资料核对](../../../docs/stage-194-eg4-public.md)。

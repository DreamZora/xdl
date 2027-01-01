# 25 MHz 灯：复用 EG4 分频核，替换板级接线

从根目录使用单个开发版 `xumi`。板级[接线表](board.toml)只给外部核对，Xumi 工程只读已有的[分频核](../eg4/yadan_blink.xum)、参数和[时钟约束](core.xumt)。`startup` 的两个输出分别控制 PLL 复位和分频核复位。保持按键释放时丢锁，前者仍为 1，后者立即为 0。

```sh
p=experiments/stage194/ti60
xumi "$p/startup.xum" --sim "$p/startup.jsonl"
xumi bench "$p/../eg4/yadan_blink.xum" -P CLK_HZ=25000000 -P BLINK_HZ=2 \
  --timing "$p/core.xumt" --test "$p/core.xumb"
xumi project "$p/xumi.toml" --emit timing
```

核对 [4 组复位电平](startup.jsonl)以及 [37,500,011 tick](core.xumb) 的 `status=sampled`、`first=null` 和每段 `checks`。L0 报告为 40 ns；两个外部 I/O 没有延时预算。先生成待对照的 Verilog 和位置表，再单独核对二者：

```sh
out=$(mktemp -d)
xumi project "$p/xumi.toml" --emit v --map -o "$out/divider.v"
xumi project "$p/xumi.toml" --verify-map "$out/divider.v.map.json" --verify-v "$out/divider.v"
xumi "$p/startup.xum" --emit v -o "$out/startup.v"
cp "$p/ti60.v" "$p/ti60.sdc" "$out/"
```

[接线顶层](ti60.v)不包含 PLL 实现，`clk` 是 25 MHz 输出而非直通的振荡器。Efinity 的接口和 STA 约束需按[外部对照步骤](../../../docs/stage-194-ti60.md)另配。

## Actions 复查

手动 CI 选 `validation=pir`。[检查程序](__main__.py)用 Python 3.11+ 标准库和 curl 核对[官方球表](https://www.efinixinc.com/docs/ti60_pinout-v1.1.xlsx)。先用 bubblewrap、ldd 把 Xumi 隔离在仅有运行库和显式输入的目录，再用 Icarus Verilog / VVP 验证[逐沿结果](tb.sv)。命令从完整检出根执行，输出目录必须是新路径：

```sh
python3 -B -m experiments.stage194.ti60 target/release/xumi "$RUNNER_TEMP/ti60"
```

按[判据](plan.md)查看 `report.json`：`wiring` 是板表与封装叠合，`native` 是两次独立 Xumi 源级测试和故障首差，`rtl` 记录两个故障和恢复。时序签核、厂家工具、原生器件镜像、独立镜像回读和上板均单列。控制器与分频核的合并验证发生在 RTL 台架，不能从两次独立仿真推断外部接线正确。

## 只跑原生时钟检查

[25 MHz 控制历史](clock.py)另测原生物理分析。上面命令的 `sample` 子目录保留本次受测的[合成器件](../../stage189/README.md#追加判据后分频和输出计数器反馈)、数字频率窗口、单寄存器与时钟事件。输入齐备时，单个 Xumi 就能重做完整检查，输出目录必须尚未占用：

```sh
s=experiments/stage194/ti60/evidence/53208555666/sample
xumi implement "$s/one.xum" --device-data "$s" --pins "$s/pins.json" --opt timing-2 --out single
```

在 `single/report.json` 查 `timing_analysis.scenarios.network.controllers.unit`。这里的位流只编码合成器件的一条时钟线、两条数据线和一个寄存器，不含 PLL 设置。不要把 `single/image.bit` 交给任何下载工具。

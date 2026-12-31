# 保留最近几次使能采样

把一级寄存器改为可以跨多次使能沿查询的采样历史。每种语言用一个参数化的 `Trial` 实现，固定引脚名与时序，允许用各自的标准库。用原配置检查兼容性，不用源码行数评判实现。

- 输入 `clk`、`rst`、`flush`、`en`、`valid` 各 1 位，`data` 是 W 位无符号数据。W 必须为正。输出 `frame` 为 W+1 位；布尔参数 TAG_MSB 为真时最高位放 valid，否则最低位放 valid，其余位放 data。
- 每个 clk 上升沿，先检查同步高复位 rst 或清空 flush，任一成立就清空全部级，即使 en 为 0。否则仅在 en 为 1 时记录一次采样，**valid 为 0 时也保留 data**。没有旁路或额外状态。
- EXTRA 是非负整数。沿后输出最近 1+EXTRA 次采样中最旧的一次，不足则补零。除首次复位前外，沿前也必须核对旧输出。综合后的寄存器位数应为 (W+1)×(EXTRA+1)。

| 配置 | W | EXTRA | TAG_MSB | 检查重点 |
| --- | ---: | ---: | --- | --- |
| base | 8 | 0 | true | 原电路 |
| mix | 13 | 2 | false | 三级、奇数宽度 |
| wide | 65 | 1 | true | 跨机器字边界 |
| edge | 1 | 0 | false | 最小字宽 |

独立参考只记录已接受的采样。每档 257 拍，先复位，再连续三拍采入 (valid=1, data=0)，第五拍停顿并清空。随后测试无效数据、保持、同时清空与使能、再次复位和伪随机组合。

1. 在各语言源码中反转 TAG_MSB 的条件，仍应生成同宽端口，错误布局应在第 2+EXTRA 拍沿后暴露。
2. 仅在测试台把 flush 接成 flush & en，保持原预期，第 5 拍沿后应首次出错。
3. 恢复正确连接，核对整个轨迹与综合后的网表。

## 复测

在仓库根运行，输出目录必须尚不存在。使用 [Chisel](../stage94/chisel/README.md)、[SpinalHDL](../stage94/spinal/README.md)、[Veryl](../stage94/veryl/README.md) 的离线缓存（`target/stage94`）、JDK 21、Icarus 12、Yosys 0.52、Python 3.10+ 和启用 [LLVM ORC](../../docs/stage-7d3.md#静态单文件构建) 的 Xumi 程序。Python 只用于对照实验。

```sh
x=target/release/xumi
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
out=target/history
python3 -m experiments.hdl_history "$out" --compiler "$x" --orc "$jit"
"$x" diff experiments/hdl_history/Trial.xum "$out/xumi/mutant/Trial.xum" \
  -P W=13 -P EXTRA=2 -P TAG_MSB=false --sim "$out/xumi/mix/stim.jsonl" --state slots
```

[台架](__main__.py)从各自源码生成原版与错版，比较 SV 和 Yosys 通用网表。输出 `report.csv` 的 `tag`、`clear` 是“拍号（从 1 开始）：预期→实际”，`depth` 为通用网表的最长组合链。Xumi 另核对解释器、ORC、Verilog、两级 RTLIL 和三种额外输出的通用网表，并要求 W=0、EXTRA=-1、TAG_MSB=1 报 `E_PARAM` 且不产生 SV。最后的 `diff` 用同一批输入检查两版，`slots` 应在第 2 拍沿后先变，`frame` 到第 4 拍沿后才变。

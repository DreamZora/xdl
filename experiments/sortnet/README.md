# 带标签的稳定排序网络

[原生示例](../../examples/sortnet/README.md)可直接用 `xumi project` 运行。本实验另用独立参考检查默认的 4 位键、4 位标签和三个流水级。每个上升沿最多接收一组，无反压；接收沿计第 1 拍，第 3 个上升沿后可见结果。

## 实现和独立判据

[Sort8](../../examples/sortnet/Sort8.xum) 按六行拓扑表静态展开 24 个比较器。每两层寄存一次，每级保存八条 12 位记录、四位长度和一位有效标记。两个数组寄存器共 303 位状态，映射中有 8 个 [Record](../../examples/sortnet/Record.xum) 和 24 个 [Exchange](../../examples/sortnet/Exchange.xum) 实例。原路号保证逆序段的非相邻交换不会打乱最终同键顺序。填充标志优先于键，不占用合法键值。

[独立参考](oracle.py)只对低 `size_in` 路按键稳定排序，不使用拓扑、比较方向或内部序号。按接收沿排期，核查沿前和沿后所有端口，首次复位只看沿后。有效空组保留有效位；气泡和复位输出全零，尾部清零。有效长度为 0～8，超界不在输入协议内。

[实测记录](results.json)覆盖 650 个上升沿：613 组接收、35 个气泡和两拍复位。第二次复位取消两组，最终交付 611 组。最长连续接收 514 拍。覆盖全部 511 个二元键模式，另以种子 82731 选择标签和随机序列；没有穷举全部四位键、标签和填充数据组合。

## 首差与硬件

[执行器](../baselines/runner.py)检查解释器和四种输出综合前后的共九条路径。以 Icarus 直接执行 SV 和 Verilog；两种 RTLIL 用 Yosys 转成 Verilog 后执行。每路再用 Yosys `synth -flatten -noabc` 综合，检查组合环并重放。下表为 Yosys 0.52 的通用网表计数，不代表器件面积或频率。

| 输出 | 源文件字节 | 综合后单元 | 其中触发器 |
| --- | ---: | ---: | ---: |
| SV | 22,507 | 1,891 | 264 |
| Verilog | 35,354 | 1,891 | 264 |
| 字级 RTLIL | 57,460 | 1,891 | 264 |
| 门级 RTLIL | 178,798 | 1,412 | 264 |

九条路径均通过完整序列。以下两种注错均在临时目录改真实源码，能通过编译，九条路径都在预期位置首次报错。样本从 1 起；样本 2 输入八个相同键、标签从 7 降至 0；样本 3 输入五个键 `[15,1,12,3,15]`，第 5 路填充键为 0。

| 注入 | 首差 | 信号 | 期望 | 错值 |
| --- | --- | --- | --- | --- |
| 原路号取反 | 4 沿后 | tags_out | 0x01234567 | 0x76543210 |
| 填充条件由 ≤ 改为 < | 5 沿后 | keys_out | 0x000ffc31 | 0x000fc310 |

## 从仓库根复测

离线核对两档示例向量、时序、稳定性和反例证据需 Python 3.10+。完整复测另需 Icarus 12.0 和 Yosys 0.52。

```sh
python3 -m unittest discover -s experiments/sortnet -t .
cargo build --locked --release
python3 -m experiments.sortnet --compiler target/release/xumi --quick
python3 -m experiments.sortnet --compiler target/release/xumi --jobs 3 --compare
```

`--compare` 在编译器摘要变化时提示，并核对工具版本、源码、向量、输出摘要、单元计数和首差。要另存完整结果，用 `--record target/sortnet.json` 替换 `--compare`；目标文件必须不存在。[原展开版及其反馈](https://github.com/DreamZora/xumi/tree/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/sortnet)用于追溯早期实验。

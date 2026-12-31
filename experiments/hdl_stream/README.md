# 用当前标准库重做三档公开电路

保留[四语言原题](../stage94/README.md)的引脚、时钟、采样、输入和独立预期。这里只改变 Xumi 的实现，结果与原来的四份作答分列。

- [两路与五路仲裁](arb.xum)只观察 grant，不引入新载荷。输入源在交付前必须保持请求；受阻时有新请求到来不能换掉旧选择。未用的数据通路可被综合消去。
- [17 位三级 FIFO](fifo.xum)允许同沿满槽替换，直接对应 fifo2。另两档要求满时即使弹出也不得入队，不能直接用同一个组件替换。

按[公共台架](../stage94/README.md#复测完整矩阵)准备 Python 3.10+、Icarus、Yosys、nextpnr-ice40 和 HX8K 模型；不需要 Scala 与 Veryl。用当前源码树的 `stdlib`，在仓库根传入尚不存在的输出目录：

```sh
python3 -m experiments.hdl_stream target/stream-comparison --compiler target/release/xumi
```

[复测脚本](__main__.py)分别用解释器、SV、通用网表和 HX8K 映射网表核对 256 步。另用 `xumi diff` 比较原稿和库版，要求复位后沿前、沿后均匹配。每档的 `diff.json` 保留结构差异，`report.json` 汇总回放、资源和三种子布线。不约束引脚位置；此处比较内部建立路径，不能据此签核接口时序。

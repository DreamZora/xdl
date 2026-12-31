# 单拍 Booth 乘法器

上升沿 n 接受一对 8 位操作数，n+1 交付完整 16 位积。展开四组重叠的
Booth 位窗。无符号模式把负数校正折入最低位；补码模式单独处理
`(-128) × (-128) = 16384`。对比[三级流水](../stage52pipe)时要对齐输出沿。
时钟上的 20 ns 是目标周期，实际裕量需要用当前网表重新布线检查。

```sh
xumi project examples/stage53logic/xumi.toml --matrix
xumi project examples/stage53logic/xumi.toml --config unsigned --emit sv > Product.sv
```

# 三级逻辑乘法器

输入在上升沿 n 采样，结果在 n+3 输出。8 行部分积按两组并行压缩，
最后分段传播进位。复位清空全部在途结果。与[单拍 Booth](../stage53logic)
相同，`MODE=1` 算无符号积，`MODE=2` 算补码积。

从仓库根验证两种模式，或导出其中一种：

```sh
xumi project examples/stage52pipe/xumi.toml --matrix
xumi project examples/stage52pipe/xumi.toml --config signed --emit sv > Product.sv
```

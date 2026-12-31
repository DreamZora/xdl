# 可变位宽、逐级可定位的乘法流水

`W` 决定两个输入的位宽，`PRODUCT_BITS = 2 * W` 在编译期推导。
每一级 [Stage](Stage.xum) 都有独立实例路径 `delay[i]`，单独保存一份全积。
默认配置和补码配置复用[单模块流水](../stage59)的激励与复位语义。

```sh
xumi project examples/stage62mul/xumi.toml --matrix --events
xumi project examples/stage62mul/xumi.toml --config wide --events --emit sv > Product.sv
```

`wide` 用 9 位补码输入、一级中间寄存器，检查两拍后的 18 位输出，
包括 `(-256) × (-256) = 65536`。

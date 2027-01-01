# 核对原生乘法和组合乘加

用 `umul(a, b)` 求无符号全积，`smul(a, b)` 把两侧按补码相乘。三位与两位相乘得五位。
`smul` 接两个 `uint` 时返回 `uint` 位型；如果后续要作有符号比较，先明确转换。

```xumi
module sum_product(in a: uint[3], in d: uint[3], in b: uint[2],
                   in c: uint[5], out q: uint[5]) {
    let pair = a +% d
    drive q = smul(pair, b) +% c
}
```

先按三位回绕再乘，最后按五位回绕。例如 `a=3,d=1,b=1,c=2` 时，`pair=4` 按补码为 −4，
所以 `q=30`。需要保留进位时另选 `+&` 并调整后续位宽，不能只换运算符。

按 [implement](implement.md) 运行。schema 2 的器件包可用 `device.toml` 的 `role="product"`
描述组合模式。在 `circuit.json` 中，`product:s3xs2+pre+post` 表示上述三步在同一组合单元内；
`s` 为补码，`u` 为无符号。没有 `+pre` 或 `+post` 时检查对应逻辑是否在单元外。
有额外抽头时可能需要另算预加或乘积。反馈累加仍要查寄存器、暂停、复位和交付拍数。

两路 9×9 可能共享符号控制，异号时不能只按剩余通道数判断能否共放。
用 `layout.json` 核对具体站点和配置，检查时序覆盖，再独立解码镜像。

# 核对原生乘法、组合乘加与反馈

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
描述组合或寄存模式。在 `circuit.json` 中，`product:s3xs2+pre+post` 表示上述三步在同一组合单元内；
`s` 为补码，`u` 为无符号。没有 `+pre` 或 `+post` 时检查对应逻辑是否在单元外。
有额外抽头时可能需要另算预加或乘积。反馈累加仍要查寄存器、暂停、复位和交付拍数。

两路 9×9 可能共享符号控制，异号时不能只按剩余通道数判断能否共放。
用 `layout.json` 核对具体站点和配置，检查时序覆盖，再独立解码镜像。

## 同步清零的累加器

已有 `reg total: uint[5] = 0`、高有效同步清零和 `next total = en ? total +% term : total` 时，
若 `term` 是五位全积，器件声明对应的 `register` 后可在一个上升沿直接累加。
检查 `clocked_product:` 和 `+feedback`；只有前缀、没有 `+feedback` 的是普通输出寄存器。
插入一拍暂停，再在禁能时清零，分别确认保持与归零。检查 `feedback_period`；
缺项时要补对应速度角的 `feedback_period_ps`，不能拿输出延迟代替它。

两条乘法器相加时，`+direct_out` 与 `+direct_in` 表示前级全积直接送到后级加数端。
逐位核对前级 Q 和后级 C 是否同线，普通开关不能接入。只提供普通模式时不要预期专线。

## 两路乘法争用最后一个通道

schema 2 按可观察的依赖分配乘法器。只写给无用寄存器的反馈不应占走有效累加链；
经另一个寄存器、`sync_level` 或 RAM 写口传递的值仍需保留。
若两个独立乘积争同一组合模式，且器件另有可用的逻辑表，在 `report.json` 查
`mapping` 或 `optimization.candidates` 中以 `alternate-` 开头的备选。
对照 `circuit.json` 里实际乘数引脚和输出去向，不能只查硬块数量。两个同型运算都要完成，不作分时复用。

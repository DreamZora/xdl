# 分频计数、比较和两份灯状态共用一张表

本例在[七个比较位置](../README.md)外同时接入六段进位、23 位计数反馈、两级复位释放、片内灯和输出寄存器。十个计数位的屏蔽使能、灯的异或输入与输出寄存器的使能均来自同一个判断。除了接着计数位 10 到 13 的四输入表，其他位置只能做固定功能。所有连接均为合成的直接连线，镜像只传这张表的 16 行，不代表真实器件数据。

在仓库根用原[分频灯源码](../../../../stage197/tdcarry/divider.xum)运行：

```sh
d=experiments/stage187/logic/scarce/feedback
out=$(mktemp -d)
for key in 3 0 2 1; do
    xumi implement experiments/stage197/tdcarry/divider.xum -P KEY="$key" \
        --device-data "$d" --pins "$d/pins.json" --seed 1 --out "$out/$key"
    od -An -tx1 "$out/$key/image.bit"
done
```

预期分别为 `08 00`、`01 00`、`04 00`、`02 00`。每个有效沿前若当前计数为 5,996,927 + 1,024 × KEY，本沿计数归零，两份灯同时翻转；否则计数加一并按 23 位回绕，灯保持。KEY=4 违反原工程约束；只在故障测试中去掉约束，预计能交付 `10 00`，但在计数 6,001,023 处留下位 12，结果为 4,096 而不是零。

手动 Actions 选 `validation=pir`，看 [fabric_scarce_divider](../../../../../tests/fabric_scarce_divider.rs)。检查 79 处实际站点、进位、时钟、复位、同一根使能线与镜像，在终值附近、23 种单比特偏差及回绕处分别检查亮和灭。删除唯一可编程位置必须拒绝；把使能行清零，两份灯都将错过翻转。另用两张二输入表串联再接固定与门做奇校验，要求仍能由一张可编程表驱动下一张表。

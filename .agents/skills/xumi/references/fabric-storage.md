# 用存储合同选择物理 RAM

先看 [Xumi 的端口规则](../../../../docs/storage.md#ram-端口与冲突)。
对同钟同步存储，用 `read_old` 取写入前的字，`read_new` 取按掩码合并后的字。
`we=1` 且掩码全零仍不改存储；`re=0` 时读口保持。不要为了放进某种硬块改变同址行为。

在仓库根运行，`x` 是使用的程序，交付目录须不存在：

```sh
d=experiments/stage190/storage
"$x" device check "$d"
"$x" implement "$d/examples/tensor.xum" --device-data "$d" \
  --image "DATA=$d/examples/weights.hex" --pins "$d/examples/pins.json" \
  --opt area-3 --out tensor-build
```

[电路](../../../../experiments/stage190/storage/examples/tensor.xum) 的每个 4 位有符号字分到两个
2 位银行。`image.bit` 应为 `95 3c 06`。改用 `timing-3` 和新目录，快速出口应给 `95 3c 0e`。
将 `read_old` 改为 `read_new` 后重做，检查同址写：原字 9、数据 6、掩码 A 的读值应由 9 变为 3，
两者下一次读都为 3。确认 `report.json` 的 `timing_analysis.scenarios` 包含读写两个时钟脚的检查。

编写[器件描述](../../../../docs/stage-190-storage.md)时，`role="memory"` 使用 `behavior`
指定同沿读旧、读新、跨口碰撞读值未知、反沿写或互斥单口。必须显式给出写使能极性、精确几何、上电行为和各个物理脚。
反沿写模式检查事务捕获寄存器和高电平半周期预算。共享单口要求同址且能证明读写互斥。
缺数据文件、掩码、时序弧或配置映射时补齐原始数据，不把未核对项当作零。

共享单口在 `en` 有效时按 `we` 选择读写，可写：

```xumi
port saved = read_old(rows, addr, en & !we)
write rows(addr, data, en & we)
```

[独立使能示例](../../../../experiments/stage190/storage/enabled/README.md)不需要额外的表。
检查 RAM 的 `EN` 接 `en`、高有效 `WE` 接 `we`；写入时和 `en=0` 时均保持上次读数。
只把读条件改成 `en` 会允许读写同时发生，不可再用 `shared_hold`。

没有初始化能力的 RAM 模式写 `init = {power_up="unknown"}`，站点不写 `base`。
只匹配未指定初值的源 RAM（如 `ram rows: uint[4] depth 4`）。显式全零也必须选有位表的模式。
用 `--events --known-bits` 查未写位：[示例](../../../../experiments/stage190/storage/power-up.md)首拍掩码 A 写 6，
同址读新得到 `value=2, known=10`，读旧则 `known=0`。

初值按连续位分组映射时，在器件的存储模式写 `init = {start=0, repeat=[2,0,1]}`。
逻辑位 0…5 分别落到站点基址加 2、0、1、5、3、4。每组偏移必须是完整排列，组长须整除总位数。
不规则映射改用完整 `offsets`，不能与 `repeat` 混用。再按[实际传输](fabric-encoding.md)核对每字节的位序。

若组间空出几位，或组序、行号、帧号都要换算，用 [`init.axes`](../../../../experiments/stage191/initialization/axes.md)。
例如 4×2 位的存储写 `init = {start=1, axes=[{offsets=[2,0]},{count=4,stride=8}]}`，
八个逻辑位应落到基址加 3、1、11、9、19、17、27、25。首轴变化最快，单位是位。
轴长乘积必须等于全部初值位数；不要与根 `offsets`、`repeat` 或未知上电混用。

## 两个端口不能保证同址读值

在器件包声明 `behavior = "collision_undefined"`，设计里仍用 `read_old` 或 `read_new`。
[直连例子](../../../../experiments/stage190/storage/noncolliding/split.xum)读请求为 `re`，
写请求为 `!re`。可并行读写时，按**写字的行号**排除同址；选字位和掩码不能替代互斥。
若出现 `cannot exclude same-word collision`，检查原请求或选择有相应保证的块，不擅自丢弃请求。

```sh
d=experiments/stage190/storage/noncolliding
"$x" implement "$d/split.xum" --device-data "$d" --image "DATA=$d/rows.hex" \
  --pins "$d/pins.json" --opt area-3 --out guarded-build
```

`image.bit` 应为 `a9 74 01`。把逻辑写使能从 `!re` 改为 `re` 应拒绝。改为读新也须拒绝碰撞。

## 宽写窄读

[完整例子](../../../../experiments/stage190/storage/asymmetric/split.xum)每行 18 位，同沿按 `re` 锁存行和选择位。
偶地址取低 9 位，奇地址取高 9 位；停读时两者都保持。不要直接用当前的 `rd` 选择上一拍的读结果。

```xumi
port sample = read_old(rows, slice(rd, 9, 1), re)
next lane = re ? bit_at(rd, 0) : lane
drive q = lane ? slice(sample, 17, 9) : slice(sample, 8, 0)
```

```sh
d=experiments/stage190/storage/asymmetric
"$x" implement "$d/split.xum" --device-data "$d" --image "DATA=$d/rows.hex" \
  --pins "$d/pins.json" --opt area-3 --out narrow-build
```

`circuit.json` 除 I/O 外应只有一个块，`image.bit` 应为 1,153 字节，末字节为 `01`。
[物理模式](../../../../docs/stage-190-storage.md#宽写窄读)用 `width = 18`、`read_width = 9`。
写读宽比须为 2 的幂，只对同域分离端口且没有额外宽字消费者的图尝试折叠。
改读宽为 8 或用 `we` 更新选择位，此合成器件必须拒绝。实际器件另查跨口冲突保证。

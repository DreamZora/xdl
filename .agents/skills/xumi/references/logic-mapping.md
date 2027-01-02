# 从单元图核对查找表和固定门

在 [implement](implement.md) 的输出目录查看 `circuit.json`。同一逻辑可落在一张大表，也可拆到多张小表。
schema 2 的表大小逐单元判断，不用整片的最大输入数推断。

- 对 `kind="lut"`，`params` 是按地址从低到高排列的真值；4 项表示两输入表，512 项表示九输入表。
  取 `inputs.I0` 的信号作最低位，`I1` 作下一位。未接脚对应的两半真值必须相同。
  例如 `params=[0,1,0,0]` 表示 `I0 & !I1`；把两根线互换时应同时改成 `[0,0,1,0]`。
- 对 `kind="truth:0001"`，按同样地址顺序读出固定的与门；没有可编程真值参数。
  仅固定门的器件也能接直通线。`mapping` 为 `fixed` 时优先保留固定门，给其他函数让出查找表。
  报 `no matching table or fixed truth` 时核对实际支持的方程和地址顺序。比如用 `truth:0010` 实现
  `a & !b`，应在单元图看到 I0 接 b、I1 接 a；将 a、b 交换后，输入 10 将从 1 错成 0。
- 用 `layout.json` 对应实际站点与走线。单元数相同不代表占用相同，不可把少一层逻辑直接换算成时钟频率。
  命中 `cut search budget` 时只表示本次搜索受限，不能断定器件放不下。

固定门旁仅有少数通用表时，`mapping` 中的 `exact-` 表示该候选按实际输入数匹配表、按原脚序匹配固定门。其他候选仍可填充闲脚或换脚。用[七位置比较器](../../../../experiments/stage187/logic/scarce/README.md)检查：

```sh
xumi implement compare.xum -P KEY=2 --device-data . --pins pins.json --out two
```

只有 `ten` 位置可写，期望 `04 00`。改为 KEY=3 并换输出目录，期望 `08 00`。单看资源总数无法确认第 10 至 13 位都能接到唯一的表。

`exact-reserved` 优先把比最小可编程表更小的固定门留给直接接到输出、寄存器或硬块的逻辑。`exact-direct` 还会优先让表直接从输入、状态或硬块取值。普通候选仍可级联。若另一条支路新增反相器后比较器映射有变化，检查反相器服务的实际端点，不要仅按重复的门名判断冲突。

两个输出共用一个位置时，逐个核对站点的 `pins`、`base`、表内 `address` 和 `resources`：

- 两口接同一根输入导线时只能用同一信号。报 `need 9 distinct signals` 而只有 8 根输入线时，应换可容纳的站点组合。
- 两口的参数写到同一位时，换脚后也要逐行相容。配置写入冲突不能靠调换处理顺序解决。
- 每个输出都要有自己的可用出口。报告的 `mapping` 含 `-paired-` 表示尝试了联合换脚，不表示可以跳过时序和实际镜像核验。

对具名器件显式[选档](profile.md)时，`mapping` 含 `-arrival` 表示按输入到达顺序重排了部分表脚。检查 `circuit.json` 的输入和真值行，再查获选布局的实际路径与各角保持裕量。以[三输入表](../../../../experiments/stage195/pins/device.toml)为例，在该目录运行：

```sh
xumi implement mask.xum --device-data . --pins pins.json --opt timing-3 --out ordered
```

逻辑仍是 `a & !b`。该表中脚较慢，`b` 从中脚换到末脚，镜像应为 `0a 61`。关闭选档并换新输出目录，原始接法应为 `22 51`。缺时序数据不能据此认定某脚更快。

核对[加法](../../../../experiments/stage187/adder/device.toml)时，分开查段间进位与最高位。在该目录运行：

```sh
xumi implement full_sum.xum --device-data . --pins pins.json --out wide
xumi implement wrapped.xum --device-data . --pins wrapped.json --out wrap
```

`+&` 交付 `77`，`+%` 交付 `27`。两者的 2 位段 `QCO` 都须接到 3 位段 `CI`；只有前者将末段 `QCO` 送到 q[5]。多角检查缺弧时先核对每个和位受哪些操作数位影响，再查实际穿过的进位开关。

## 加一的两个入口

在[三位加一示例](../../../../experiments/stage187/adder_entry/README.md)目录运行：

```sh
xumi implement increment.xum --device-data . --pins pins.json --seed 1 --opt timing-3 --out wide
```

预期镜像 `1d`。若 `mapping` 含 `adder-ci-`，在 `circuit.json` 中查 `a[0]`：原信号送入 CI，另一支反相产生 `q[0]`。高段从 `a[1]` 算出 `q[1]`，最后的进位是 `q[3]`。本例慢角到 `q[0]` 和 `q[3]` 的最长时间分别为 90、200 ps；断任一支路都会使原布局失效。

## 不必按门手写比较和清零

```xumi
let tick = count == 5_999_999
next count = tick ? 0 : count +% 1
```

`mapping` 中的 [`word-match-`](../../../../experiments/stage187/logic/word-match/README.md) 表示根据实际接线建议了等值分组。核对比较常量每一位恰好进入一次，以及反相后对应的表行。[`guarded-`](../../../../docs/stage-187-guarded.md) 表示物理实现能证明部分选择器冗余：命中时加一得 6,000,000，只有其中为 1 的十位需要清零。分组、直连和清零分别查实际驱动；某位能省门不保证器件有直连。若选中 `guarded-access-`，沿和位到寄存器 D 查保留下来的选择门，它可能是该输出唯一能走的路。仿真仍按原方程处理未知位。

# 用具名模式描述器件：schema 2

要换器件的引脚、逻辑或真值表次序，改器件目录中的 `device.toml`。板级引脚仍由工程在 `--pins` 指定。[整份示例](../experiments/stage184/description/device.toml)用三条开关把两个输入接到一张表，再把表接到输出。以下命令从仓库根运行，两处输出目录都须是新目录。

```sh
d=experiments/stage184/description
xumi device check "$d"
xumi device compile "$d" --out named-part
xumi implement "$d/examples/demo.xum" --device-data "$d" --pins "$d/examples/pins.json" --out named-xor
```

`check` 检查器件自身，`compile` 在没有设计和板级接线时编制数据。`implement` 可直接读原目录。按[接线和位序](../experiments/stage184/description/README.md)手算，`named-xor/image.bit` 应只有一个字节 `6e`。用 `report.json` 的 `device_bindings` 查原名、行号和逻辑端口对应；镜像验证应另外从字节恢复。不能用编制或编码成功代替器件验证。

## 根记录决定边界

- `schema=2`，`part`、`package`、`revision` 是非空字符串。用工程设备声明的 `[config].fabric_sha256` 锁定原始 TOML 字节；内联开关也受同一锁约束。[schema 1](../experiments/fabric/contract.md) 仍用 `device.json` 和 `switches.bin`。
- `wires`、`resources` 是两个具名列表，分别列出导体和排他资源。可选 `regions` 为区域名列表，`pools` 为名字到正整数容量的表。同一类名字不能重复，名字不能含控制字符或首尾空白。
- `bits` 是配置位总数，地址从 0 开始。`ones` 可列默认置一位，其余为 0。初值可以被显式清零。传输次序见 `[recipe]` 和[分区帧、条件省零与纠错](stage-191.md)。例中 `source=[0,1]` 从第 0 **位**取 1 **字节**，`order="msb"` 把地址 0 放到最高位。编制时令全部配置位为 1，检查最大载荷、条件范围及源覆盖；交付时仍须检查实际配置。
- 可选 `requires` 是实现必须认识的能力名列表，支持 `logic`、`table_tree`、`registered_table`、`tiles`、`fixed`、`register`、`routing`、`pools`、`regions`、`channels`、`timing`、`scenarios`、`groups`、`frames`、`product`、`adder`、`memory`、`interfaces`。未知项、错拼字段和缺少必填项都会报错。未列入 `requires` 也不会跳过已写入的规则。

## 复用整块接线

在 [双单元样例](../experiments/stage184/tiles/device.toml) 中，`[tile_types.pair]` 只写一次查找表、三个方向开关及其配置。顶层在 `requires` 中列 `"tiles"`。两处位置各写一行，坐标和配置起点可以独立改变：

```toml
tiles = [
  {name="west", kind="pair", x=1, y=0, base=0, ports={a="a", b="b", q="q"}},
  {name="east", kind="pair", x=3, y=2, base=8, ports={a="c", b="d", q="r"}},
]
```

瓦片类型声明 `ports`、`wires`、`resources` 和局部 `sites` 或 `switches`。实例 `ports` 必须把每个端口接到显式列出的顶层导体。封装脚由顶层站点绑定。内部导体、独占资源、站点、开关与 `share` 用“实例名.局部名”区分；不同实例不会因同名共享。模式、池和区域引用顶层声明。顶层信号不得绕开端口接入内部导体。实例名不能含句点。

站点坐标相对于实例，`base` 同时平移站点参数起点和站点、开关固定写位。实例按声明顺序追加到顶层记录后。右侧的 `east.cell` 位于 (4,3)，基址 8；`east.exit` 从 `east.z` 接到 `r`，写第 14 位。按全名查原始记录行；时序角、通道和组写同样可引用展开后的全名。全局配方与组内位地址仍为绝对值。模板仅一层，不能嵌套、包含命令或动态计算。单次展开按类型文本和实际展开的名字计费，上限 64 MiB；实体仍须满足原有字段、图规模与配置预算。坏引用和未例化的类型在编制时拒绝。

## 一个模式可以在多个位置实例化

`[modes.<名字>]` 声明物理脚名和行为。下表的“逻辑脚”供核对归一化结果，不是对物理脚名的限制。

| role | 模式必填项 | 逻辑脚 |
| --- | --- | --- |
| `input` / `clock` | `output`，分别为数据输入和时钟输入 | O |
| `output` | `input` | I |
| `register` | `input`、`clock`、`output`、`edge="rising"` 或 `"falling"` | D、CLK、Q，可选 EN、SRST 或 ARST |
| [`product`](stage-190-dsp.md) | 操作数、符号、位宽与引脚 | 由算术模式决定 |
| [`adder`](stage-187-adder.md) | 非空 `a`、等长 `sum`、`initial` 或 `carry_in`，可选等长 `b` 和 `carry_out` | A0 起、Q0 起，可选 B0 起、CI、QCO |
| [`memory`](stage-190-storage.md) | 深度、位宽、读写行为、控制和数据端口 | 由端口与掩码合同决定 |
| `fixed` | `inputs`、`output`、二态字符串 `truth` | I0 起、O |
| `logic` | `inputs`、`output`、局部图 `nodes` 及其输出 `result` | I0 起、O |
| [`table_tree`](stage-187-logic.md#具名表树和表内寄存) | `inputs`、`output`、表节点 `nodes` 和根表 `result` | 按叶分组的 I0 起、O |
| [`registered_table`](stage-187-logic.md#具名表树和表内寄存) | `logic` 的字段加 `clock`、`edge="rising"` 或 `"falling"` | I0 起、CLK、Q |

寄存器按声明的单沿采样，默认无控制脚；可声明 [`enable`、`sync_reset` 或 `async_reset`](stage-190-reset.md#使能与同步复位直连)。上电值没有保证。把数据脚取名 `CLK` 不会使它变成时钟。固定函数的第一个输入为行号最低位，按行号递增给出 `truth`；两个输入的与门为 `"0001"`，第一个输入为 1 且第二个为 0 的函数为 `"0100"`。无输入常量写 `inputs=[]` 和一行真值。器件可以没有可编程表。

每个 `[[sites]]` 给出唯一 `name`、引用的 `mode`、整数 `x` 和 `y`、非空 `resources`、全部物理脚到导体的 `pins`。仅输入、输出、时钟模式填写封装脚 `pad`；有可编程字段的模式填写基址 `base`。同一位置的互斥模式用不同站点记录并共用排他资源。可选的 `region` 必须已声明；它标出归属，不会自动产生跨区连线。

### 分表、地址顺序和反相

下例两张二行表以 `a` 寻址，`b` 为 1 时选择反相的上半表。若站点 `base=8`，逻辑行 0、1、2、3 分别写配置位 8、9、10、11；上半表写逻辑值的反码。

```toml
[modes.split]
role = "logic"
inputs = ["a", "b"]
output = "z"
result = "choice"
nodes = [
  {name="lo", op="table", address=["a"], start=0},
  {name="hi", op="table", address=["a"], start=2},
  {name="neg", op="not", input="hi"},
  {name="choice", op="mux", select="b", low="lo", high="neg"},
]
```

- `inputs` 排逻辑脚，`address` 排物理表的地址位，两者均低位在前。`table` 的 `start` 表示连续偏移，不连续时改用 `offsets=[...]`，每行一项，二者只填一个。最终位址为站点基址加偏移。
- `not`、`mux` 和 `xor` 可组成地址和输出函数；`xor` 使用 `left`、`right`。局部引用可先用后定义，必须无环，所有节点都应通向结果。地址和选择信号只由输入决定；不能让地址选择依赖可编程位，或对两个独立配置位直接做异或。
- 这一版 `logic` 只接收每一逻辑行恰有一个独立可编程位的单输出图。有 k 个输入就有 2^k 行，各模式分别计算。即便本次设计相邻两行相同，也不能把两行映到同一地址。跨站点或跨开关使用同一位时必须共同满足写值。
- [实现](../src/fabric/description/logic.rs)按工作量限制展开：模式与实例合计最多 4,194,304 个稠密行，局部图按行数乘输入、节点和依赖总数累计，最多 67,108,864 次。超预算表示当前编制工作过大，不是器件不支持这种输入数。

### 表内别名和跨站共享要分开处理

`device check`、`device compile` 与 `implement` 在读入阶段都拒绝表内别名。先看模式的源行，再看 `configuration bit` 后的站点、表名与 `physical row`。例如[双出口例](../experiments/stage184/description/README.md#同一物理位跨站时先报表内别名再给出声明位置)中，upper 的逻辑行 4、8 误用同一偏移 1。查表要看物理行 1、16；基址 32，故要查的配置位是 33。wide 也声明了位 33，但与 upper 互斥，不必改它。

同一模式有多个实例时，列出首个有合法位址的实例及同位的表声明；超出诊断预算会标出省略。该列表只解释位址，不代表站点已被选中或写入了某个值。修复后用 [`device inspect --bit`](stage-196-inspect.md) 对照合法包的参数和其他潜在写入者。

## 连线、容量与延迟

`[[switches]]` 以唯一 `name` 指明 `from` → `to` 两条不同的导体。物理双向要列两条。可指定 `invert=true`；最终必须以正确极性到达接收脚。`writes` 必填，如 `[{bit=4,value=true}]`；空数组明确表示常通。站点也可填写固定 `writes`。固定写入都是绝对位址，不随 `base` 偏移。同条记录不能重复写同一位，站点固定写入不能与本表重叠。

设根表 `pools={lane=2}`。站点或开关的 `claims={lane=1}` 表示占一份。需要共享同一物理通道时添加 `share="east"`。同名通道必须申请相同的非空资源组，且只有同网同极性才能共用。容量池与站点的排他资源分别检查。

可选的 `[channels.<名字>]` 声明某区域的布线通道。例如，根表已有 `regions = ["north", "south"]` 和相应的导体名时：

```toml
[channels.upper]
region = "north"
capacity = 3
wires = ["n", "stub", "n_spare"]
```

`region` 必须已声明。容量是这段通道内互不重复的物理导体数，必须为正且与列表长度一致。跨区长线可以在不同通道中分别出现。通道用于比较[同分方案的局部拥塞](stage-185-policy.md#同分时怎样核对局部通道)，不增加面积池占用或取代 `pools` 的硬限制。[完整样例](../experiments/stage185/channels/device.toml)包含默认通向支线的开关。

给出非零开关延迟或模式弧时，在根表填写 `timing_source`。时间单位为整数 ps。开关 `delay_ps=0` 或缺省表示延迟不详。模式 `arcs` 使用物理脚名，外部虚拟端点 `PAD` 保留给 I/O。输入和时钟为 PAD 到输出，输出为输入到 PAD，逻辑为输入到输出，三者都用 `kind="comb"`。表树使用实际输入脚到最终输出的组合弧。表内寄存使用每个地址脚到时钟的 `setup` 和时钟到寄存输出的 `tcq`，不另加组合延迟。寄存器示例：

```toml
[modes.storage]
role = "register"
input = "sample"
clock = "tick"
output = "state"
edge = "rising"
arcs = [
  {kind="setup", from="sample", to="tick", delay_ps=-3},
  {kind="tcq",   from="tick", to="state", delay_ps=21},
]
```

建立时间可为负，传播延迟须为正。不同模式即使同为寄存器也保留各自的时序。可选 `[scenarios]` 按场景引用开关、模式和物理引脚，不能拿逻辑脚名代替。未提供的弧仍是缺项。

## 如何复查

在 Actions 中运行 `cargo test --locked --test fabric_description`。对照[预登记](../experiments/stage184/description/README.md)和[测试](../tests/fabric_description.rs)分别检查一字节实现、九输入分表的全部 512 行、无 LUT 器件、同端点异极性开关、时序角色与非法输入。这里的器件是公开构造输入；[第 184 阶段验收](roadmap.md#第一批并行交付)还需要独立作者交付的新描述和四份旧包回归。

## 同码冲突与实际导通

对同一组互斥资源、相同导线集合和封装脚，若两种模式的行为、端口角色或配置行对应不同，须有至少一处相反的固定写入将它们区分。组级补写先展开；比较时不依赖资源列表的顺序。这里不能用用户真值或初始化位猜出模式。例如一个固定与门、一个固定异或门可能没有任何可编程参数。相同接线下，两者若都没有选择位，单凭镜像无法判断硬件。例见[复核判据](../experiments/stage184/description/README.md#同一编码不能对应两种硬件行为)。

具名数据的[实际导通检查](../src/fabric/joint/claims.rs)沿每个驱动遍历整张已配置的图。可分叉到不同接收脚；再次汇入已有导体则不满足单驱动树模型，即使极性相同，也不能选其中一条短边代替完整路径。此时要给开关明确的互斥条件或选择其他合法实现。详见[同码平行开关](../tests/fabric_profile_cli.rs)。

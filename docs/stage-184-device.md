# 第 184 阶段 · 检查、编制和交接具名器件

编辑 `device.toml` 后，可以把所在目录直接交给 `implement` 试做电路。要把展开后的引脚、开关和配置位交给另一位工程师复核，用 `device compile` 制包。两条路径都只需一个 `xumi` 和显式输入，不需要安装厂商工具。

## 从一个字节核对接线

从仓库根运行。用[公开器件](../experiments/stage184/description/device.toml)描述导线、站点、功能和传输；[板级约束](../experiments/stage184/description/examples/pins.json)另将顶层的 `a`、`b`、`q` 绑到封装脚 1、2、3。输出目录必须尚不存在。

```sh
d=experiments/stage184/description
xumi device check "$d"
xumi implement "$d/examples/demo.xum" --device-data "$d" --pins "$d/examples/pins.json" --out direct
xumi device compile "$d" --out packed
xumi device check packed
xumi implement "$d/examples/demo.xum" --device-data packed --pins "$d/examples/pins.json" --out received
```

- 两份检查回执都应指明 `schema=2`、`part=demo`、`package=three`、`revision=named-r1`，6 根导线、4 个站点、3 条开关、8 位配置。交接时只传 `packed/device.pir.json`，接收方另备自己的电路与引脚。源目录不参与接收方的检查和实现。
- 两份 `image.bit` 都应只有字节 `6e`。地址 0 到 3 按顺序写入异或真值 0、1、1、0，覆盖地址 0 的初值 1。地址 4 到 6 开通三条边；地址 7 保持 0。最低地址先发、每字节高位先装。换成与门应为 `1e`。这两个函数都对称，另用 `a & !b` 区分输入次序。
- `check` 不读取设计、板约束或工程锁。通过表明数据能读入，不能推出电路可布通、时序已签核或实板可运行。实现后的独立核对要从镜像恢复实际连接和逻辑，不能把编制包重放当作镜像回读。

## 编写 schema 2 声明

以[完整示例](../experiments/stage184/description/device.toml)为起点。顶层给出 `schema = 2`、`part`、`package`、`revision`，用 `wires`、`resources` 命名导线与互斥资源，`bits` 是配置位总数，`ones` 列出默认置一的位地址。名字按原文匹配，各自命名空间内不得重名。可用 `requires` 列明必须理解的能力：`logic`、`table_tree`、`registered_table`、[`tiles`](stage-184-description.md#复用整块接线)、`routing`、`fixed`、`register`、`timing`、`scenarios`、`regions`、`pools`、`channels`、`groups`、`frames`、`product`、`memory`、`interfaces`。未知能力和拼错的字段都应在实现前报错。

### 功能和地址怎样对应

模式名由数据作者指定，角色、端口和局部函数决定行为。以下片段取自示例：

```toml
[modes.lookup]
role = "logic"
inputs = ["low", "high"]
output = "z"
result = "f"
nodes = [{name = "f", op = "table", address = ["high", "low"], offsets = [0, 2, 1, 3]}]
```

`inputs` 首项是逻辑真值行号的最低位，`address` 首项是物理表地址的最低位。这里逻辑行号为 `low + 2×high`，物理表地址为 `high + 2×low`。按物理地址查 `offsets`，再加站点的 `base` 得配置位地址。逻辑行 1 即 `low=1, high=0`，查表地址 2、偏移 1，基址 0 时置位 1。故 `a & !b` 对应镜像 `4e`；只把 `address` 改为 `["low", "high"]`，查表地址变为 1、偏移 2，镜像应为 `2e`。两者的异或真值相同。

- `table` 用连续起点 `start` 或逐行 `offsets` 二选一。`mux` 用 `select/low/high`，`not` 用 `input`，`xor` 用 `left/right`。节点可按名字前向引用，必须无环且通往 `result`。地址和选择不能依赖配置值；每个逻辑行必须归结为一个独立配置位或其反相。不能让两行复用同一位，即使当前设计两行相等。
- 固定逻辑用 `role="fixed"`、`inputs`、`output` 和按逻辑行号递增的二态 `truth`；两输入与门写 `"0001"`，不设 `base`。同一器件可以有不同输入数的表。稠密真值表按展开行数及求值工作量限额，超限时拒绝，不截短高位。
- `input` 和 `clock` 模式指定片内 `output`，`output` 模式指定片内 `input`；三者均用站点 `pad` 指明封装脚。寄存器用 `role="register"`，给出 `input/clock/output` 和 `edge="rising"`。可选 [`async_reset`](stage-190-reset.md)；寄存器不接受其他采样沿。

### 位置、连接和时序按物理名绑定

每个 `[[sites]]` 指定 `name`、`mode`、整数坐标 `x/y`、非空 `resources` 和 `pins`。必须把每个物理端口名恰好绑定到一根已声明的导线。可用 `region` 引用顶层 `regions` 中的区域。站点固定 `writes` 不能和本站的参数地址重叠。不同站点或开关可以要求同一位，实现时须核对实际选择是否一致。

每条 `[[switches]]` 用唯一 `name`、`from`、`to` 声明一条有向边，反向另列。`invert` 缺省为假，`writes` 必填，元素如 `{bit=4,value=true}`，空数组表示无条件导通。相同端点可以有多条边，不能凭端点找回某一条边的反相、配置或延迟。若声明了 `pools={track=2}`，站点和开关可用 `claims={track=1}` 声明资源用量；同一 `share` 名的用量声明须相同。

- 用 `timing_source` 标出时序来源。开关 `delay_ps` 和模式的 `arcs` 以整数 ps 表示。组合弧 `comb` 按实际端口连到输出，封装端名为 `PAD`。寄存器 `setup` 从数据脚到时钟脚，可有符号；`tcq` 从时钟脚到输出脚。传播延迟必须为正，开关的 0 表示未知。不同模式的时序分别保留。
- 多时序角用 `[scenarios]` 的 `source`、正值 `hold_scale_ps/pulse_scale_ps` 和 `corners`。各角按开关名和模式的物理脚名给传播范围 `[min,max]`，不按图下标或归一化端口名填写。[只有一侧数据](stage-189.md)时写 `{min=6}` 或 `{max=17}`，不要用 `[17]`；未给出的界保持未知，涉及它的检查不通过。见[声明与错误角色对照](../tests/fabric_description.rs)。
- `[recipe]` 指定字节内位序 `order`、校验算法 `crc` 和 `frames`。帧的 `source=[起始位,字节数]` 与条件 `when=[起始位,位数]` 单位不同。编制时用全置一的配置检查范围和覆盖，编码时再核对实际数据，见[帧与校验](stage-191.md)。

## 锁定项目与移交包

| `--device-data` 目录内的输入 | `fabric_sha256` 绑定的内容 | `data_sha256` 列出的键 |
| --- | --- | --- |
| `device.toml` | 原始 TOML 字节，包括注释、换行 | `device.toml` |
| `device.pir.json` | 包内原始 TOML 字节 | `device.toml`、`device.pir.json` |
| [schema 1](../experiments/fabric/contract.md) 的 `device.json` 与 `switches.bin` | 原始 JSON 字节；其中的 `switches_sha256` 绑定开关数据 | `device.json`、`switches.bin` |

三种输入不能混放；`device compile` 只读第一种。在工程 `[target]` 选中的设备包描述文件中，找到 `[config]`，固定 `part`、`package` 和审核通过的 `fabric_sha256`（小写十六进制）。这个设备包描述文件与物理数据目录中的 `device.toml` 用途不同。核对修改后用 `xumi project xumi.toml --write-lock` 更新工程锁，再以 `xumi implement xumi.toml --locked` 加相同的器件和引脚选项生成镜像。只换同一声明的交付形式不用改锁。

编制包的 `format="xumi.device"`、`version=1` 与器件声明的 `schema=2` 分开演进。`source` 保存完整声明，`source_sha256` 校验其字节；`device` 是展开后的站点与参数，`graph` 给出有向邻接表和配置写表，`bindings` 保留声明名、来源行号、端口和图索引之间的对应。接收端从声明重建三段数据，逐段核对规范序列化，只用重建的图。加载时仍需编译，包内也保留源文。内置摘要不证明来源可信，工程应从已审核的声明取得锁值。

例如，在包的 `bindings.switches` 里按名字找到开关 `a`，用它的 `from` 和 `index` 取 `graph.edges[0][0]`。目标导线应为 2，延迟 7 ps；从 `graph.writes` 的 `start` 位置取 `count` 项，得到 `[9]`。表项按 `2 × 位地址 + 目标值` 编码，所以这条边要求地址 4 写 1。这里的下标只在该图有效，换版后要按名字重新查找。

遇到 `E_DEVICE_DATA`，先按报出的文件、对象或编制段查错。不要重排编制包内字段、单改摘要或给旧图换一组下标。修正原声明后编制到新目录；若工程仍要求旧版本，恢复原数据。见[交接反例](../experiments/stage184/pack/README.md)和[命令行回归](../tests/fabric_device_cli.rs)。

## Rust 中也要保留原始声明

直接调用 `Synthesis::run` 或 `run_with`，传入完整的 `Description`。自行提供求解器时用 `Fabric::from_description(&desc)` 创建索引，提案的 `verify_with(&desc.bindings, &timing)` 复查配置、接口、容量和时钟网络，再允许编码。显式提供的工程时钟计划与硬接口分配不能替换原始器件的模式、端口或资源限制。裸图的 `verify()` 和旧 `implement` 入口用于紧凑数据，不能替具名包省去这些检查。时序违例与缺项的交付规则见[九档选择](stage-185-policy.md)。

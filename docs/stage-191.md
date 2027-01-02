# 191 · 配置组与分区帧

在 `device.toml` 把一组站点的共同要求写在 `[[groups]]`，把实际传输次序写在 `[recipe.frames.bank]`。前者决定哪些配置合法；后者只排列通过复查的配置。二者都不依赖厂商名、工程名或脚本。

## 先看一次换脚

从仓库根运行，输出目录须为新目录。示例是按[公开判据](../experiments/stage191/README.md)构造的两输入电路，不对应实物引脚。

```sh
d=experiments/stage191
xumi device check "$d"
xumi implement "$d/timed.xum" --device-data "$d" --pins "$d/pins.json" \
    --opt balanced-2 --out frames
```

在[引脚表](../experiments/stage191/pins.json)副本中把 `a` 从 1 改到 4，另选输出目录再跑。两种接线共用同一份[器件描述](../experiments/stage191/device.toml)。第三个实际帧的第一个 32 位字应从 `0x376` 变成 `0x0f6`。低七位仍表示同一张 XOR 表和三条导通的开关；其余三位体现了两组的差别。

| 地址 | 默认 | 触发 A（脚 1） | 触发 B（脚 4） |
| --- | --- | --- | --- |
| 7 | 1 | 空脚 5，清零 | 不写，仍为 1 |
| 8 | 0 | 空脚 5，置一 | 不写，仍为 0 |
| 9 | 1 | 不写，仍为 1 | 空脚 6，清零 |

组内的 `triggers` 用站点名，任一触发站点被选中时，所有 `members` 生效。成员可以有多个绝对位址。一组内每个地址只声明一次；触发者必须是组中的站点成员。未触发的组不要求任何位值。普通真值参数的 0 仍按参数位映射写入，不改成“不写”。

### 只有配置位，没有可放置站点

成员用 `{site,bit,value}` 指向站点，用 `{resource,bit,value}` 指向资源，二者必须择一。后一种适用于控制行或不在可放置范围内的未用脚。比如在顶层 `resources` 加入 `"control_row"`，把示例中的第 7 位写为 `{resource="control_row", bit=7, value=false}` 即可。用 `device inspect DIR --bit 7` 看 `owners`，站点成员仍用 `member`，资源用 `resource`。资源名称只指明配置归属，不产生占用、额外放置位置或触发条件。见[原始判据](../experiments/stage191/group-resources.md)。

[编制器](../src/fabric/description/groups.rs)将组内要求并入各触发站点的固定写集合，以便放置、搜索撤销与配置复查都看到同样的要求。重复同值合并，和触发站点自己的可编程字段重叠或对同一触发者提出相反要求时拒绝；不同触发者之间的冲突取决于实际选址。展开写入和局部表共用字段预算。`report.json` 的 `device_bindings.groups` 保留组名与成员。

## 帧长、纠错和发送次序

[原帧语法](../experiments/fabric/encoding.md)继续支持连续块、条件及裁零。普通帧可选 `ccitt_false`、`x25`、`umts` 或 [`modbus`](stage-191-modbus.md)。具名描述的 `requires` 可列 `groups`、`frames`。schema 2 中，有 `source` 且使用 `when` 或 `trim` 时须以根字段 `zero_reset` 标明硬件复位到零的依据。工具检查声明存在且非空；内容须由器件作者核实。CRC 的 `reset=true` 不是硬件复位。schema 1 仍按原包合同读取。

一个 `[[recipe.frames]]` 里的 `bank` 代替 `source`，不可再指定 `source`、`when` 或 `trim`。原有静态 `data` 在帧组之前，外层长度计算整个负载。前缀、头部校验、负载校验和尾部顺序不变。

1. `frame_bytes` 必须是 `word_bytes` 的正整数倍。`records` 依给定顺序发送；每条的 `region`、`address` 是区号和区内地址，二元组在同一帧组中唯一。`source` 是该帧第一个配置位的**位址**。不按物理地址重排。
2. 可选 `fields` 的每项给出 `field`、正数 `bytes` 与 `endian="big"` 或 `"little"`。按列出次序写区号 `region`、地址 `address`、帧数据字节数 `length` 或字数 `words`。数据长度不含头和填充。字段不得截断，每头总长最多 256 字节。
3. 不声明 `ecc` 时取满一帧配置。声明时，先在物理位 `at` 处留出校验字段，配置位按地址递增填入其余位置。用扩展汉明码，`runs` 逐段给出物理位数 `bits` 和起始校验矩阵列号 `column`，包括校验字段所占的位置。列号为递增的 32 位无符号数，0 和二次幂留给校验位，各段不能交叠或跨过保留列号。段长总和必须等于一帧位数。
4. 设最大列号占 k 位。对值为 1 的数据位异或对应列号，结果低位在前放进 k 位校验字段，再补 1 位使全帧具有偶数个 1。每帧独立计算。示例 k=12，`at=1600`，每个 101 字帧从源取 3,219 位。首帧仅将字 0 的最低位置为 1，列号 `0x320` 有三个 1，总奇偶位为 0，所以字 50 的低 13 位应为 `0x0320`。另见[公开算法与手算](studies/fabric-formats.md#从配置特征到真实镜像还差什么)。
5. `recipe.order` 决定每字节内物理位 0 的权重，`bank.endian` 决定每个字的低地址字节先发（`little`）或后发（`big`）。相邻区域变化处及最后一条后，补 `padding` 个全零帧，不带头。流校验按实际字节顺序包含填充。扫描预算也计入头、纠错和填充位。

## 连续的帧地址不必逐条计算

把[换脚示例](../experiments/stage191/device.toml)的 `records` 换成下面两行，仍是相同的三个帧，包含中间的全零帧。

```toml
records = [
    {region=0, address=0x1234, source=3219, repeat={count=2}},
    {region=1, address=0x2010, source=0},
]
```

每段从首项算起发送 `count` 条。区号不变，地址默认加 1，来源默认加一帧的**数据位数**，不含 ECC、头或填充。因此第二条地址为 `0x1235`，来源是 `6438`，而非 `6451`。若按交错次序发送，在 `repeat` 内分别给出 `address_step` 和 `stride_bits`。次数和两个步长都须为正。相邻段的区号相同就不在段间填充。

只在读取具名描述时展开，编制包仍逐条列出记录。按[判据](../experiments/stage191/bank-ranges.md)在分配前检查末地址、末位与总预算；展开后照常检查地址唯一性、字段是否放得下和每一位是否有来源。要让每段有独立的长度和流校验，请改用普通帧的 `repeat`，不要重复整组 `bank`。

## 区分负载长度、外部块长与文件头校验

有些传输协议把命令、数据、校验字和尾部填充视为一个块。写在块外的长度不参与局部校验。用[三脚器件数据](../experiments/stage191/blocks/device.toml)编制独立包，再用单个 `xumi` 交付：

```sh
d=experiments/stage184/description/examples
xumi device compile experiments/stage191/blocks --out block-pack
xumi device check block-pack
xumi implement "$d/demo.xum" --pins "$d/pins.json" --device-data block-pack --out blocks
```

`blocks/image.bit` 应有 1,260 字节。文件头 77 字节，随后是四块。每块前的长度依次为 `00 10`、`00 38`、`00 20`、`24 50`，即 16、56、32、9,296 位。第二块写 `6e`、两字节校验和四字节零；改用与门时逻辑字节变成 `1e`，两级校验也要跟着变。

```toml
[recipe]
order = "msb"
crc = "umts"
block_length = 2
header = [
    {text="lane:"}, {crc32_mpeg2="blocks"},
    {text="\nwire:"}, {crc32_mpeg2="transfer"},
    {text="\n\n"},
]
frames = [
    {data=[0x53, 0x13]},
    {source=[0, 1], checksum=true, zero_pad=4},
    {reset=true, data=[0xd3, 0xa5], checksum=true},
    {zero_pad=1162},
]
```

- `frame.length` 数负载**字节**，位于前缀之后，参与局部校验。可选的 `recipe.block_length` 则用 1～8 字节大端数记录每个实发块的总**位**数，不含它自身。每个 `frames` 条目对应一个块，若含 `bank` 则整组仍只算一个块。省略的块不发长度，不影响任一校验。字段装不下就拒绝，不截断。
- `crc="umts"` 选择 CRC-16/UMTS：多项式 `8005`，初值 0，不反射也不异或，高字节先发。`reset=true` 在该块前清零，否则从前块续算。例中第一处校验覆盖 `53 13 6e`，第二处只覆盖 `d3 a5`。原有 `header_checksum` 仍是**块内**负载之前的校验，不是文件头。
- `zero_pad` 是 `suffix` 后追加的零字节数，计入块长和后续校验。申请内存前按位扣除[扫描预算](../experiments/fabric/encoding.md#给器件数据作者)，条件未满足或命中缓存也要检查。固定字节串仍限每帧合计 256 字节。
- 可选的 `recipe.header` 按序输出固定文本及校验字段，总共至多 4,096 字节。文本限非空可打印 ASCII、制表符和换行符（CR、LF）。每个 `crc32_mpeg2` 写 32 个字符，**最低位在前**；多项式 `04c11db7`，初值 `ffffffff`，不反射也不异或。`blocks` 拼接实发块，`transfer` 另外计入每个外部长度；都不计文件头。这里的 `lane:` 与 `wire:` 只是示例字串。
- [常驻缓存](stage-193-frames.md)复用块内字节，外层长度和文件头总是按本次实际输出重新计算并计入 `rebuilt_bytes`。任一传输声明变化会使旧缓存失效。没有新字段的 schema 1、2 包沿用原字节和原规范 JSON。
- [试用 Rust 接口](../src/fabric/encode.rs)保留 `encode`、`encode_incremental` 和 `Crc: Copy`。仓外若用字段齐全的结构体字面量，需补 `Recipe { block_length: None, header: vec![], … }` 和 `Frame { zero_pad: 0, … }`，或改用 `Recipe::new(order, crc, frames)` 和 `Frame { source: Some((0, 1)), ..Frame::default() }`。穷举匹配需处理 `Crc::Umts`。

[独立读取器](../experiments/stage191/transport.py)从镜像逐位复算，检查长度、命令、尾部、两级校验与四种输入。用两级校验均正确的与门镜像作为异或错稿。该夹具只检验传输层；真实器件还需独立的资源、路由和配置位映射。

### 等长块也要逐块计长

在 [1,259 帧的合成传输样例](../experiments/stage191/span/README.md)中，首帧与前导命令共用 CRC；其他 1,258 帧各自重新开始。三条声明可写为：

```toml
[recipe]
order = "msb"
crc = "umts"
block_length = 2
frames = [
    {data=[0xec,0xf0,4,235]},
    {source=[0,488], checksum=true, zero_pad=4},
    {source=[3904,488], repeat={count=1258}, reset=true, checksum=true, zero_pad=4},
]
```

- `repeat` 只用于具名描述的普通 `source` 帧。第 i 帧的起始**位**为 `source[0] + i × stride_bits`，i 从 0 到 `count−1`。`count`、`stride_bits`、每帧来源字节数均须为正；步长省略时为每帧来源字节数乘 8。不要求字节对齐。步长留下的间隙仍须由其他帧覆盖。
- 只移动来源。每帧各自执行固定字段、长度、条件、裁零、重置和校验。条件位 `when` 的起点不动，关闭时整组都不发。原有 `zero_reset`、非零位不得遗漏和总扫描预算仍有效。不与 `bank` 合用；一个 `bank` 只有一个外部块长。
- [编制时展开](../src/fabric/description/frames.rs)为原来的独立帧。每份追加副本计 256 个描述预算单位及实际复制的静态字节数，合计上限 64 Mi，另按原规则核对所有来源、填充和长度。普通声明没有新增预算。原始 JSON 不增加字段；包内保存原 TOML 和展开结果。[缓存](stage-193-frames.md)按展开后的帧序号和实际来源比较。
- 这里只借用[公开传输几何](stage-197-frames.md)，没有映射实际器件。本例每个数据块由 488 字节、两个校验字节和四个零组成，外层位长为 3,952。计入两字节长度和独立的六字节前导块，三条声明交付 624,470 字节。

### 从 RAM 初值发出一个独立传输块

[直连样例](../experiments/stage191/initialization/device.toml)用 `init.repeat` 控制组内位序，`order` 控制字节内位序。使用 512 行、每行一个 18 位十六进制字的文件：

```sh
d=experiments/stage191/initialization
xumi implement "$d/initial.xum" --image DATA=experiments/stage190/storage/asymmetric/rows.hex \
    --device-data "$d" --pins "$d/pins.json" --out target/one-block
```

图只含内部观察点和固定直连。输出应为 1,164 字节，起始六字节为 `24 50 ed 00 00 04`。[独立判据](../experiments/stage191/initialization/README.md)另用位置标签排除跨字、跨字节错序。这个块没有配置整片器件所需的命令和主帧，不能用于下载。

## 从已复查的位表到传输

原生路径把配置值按八位一字节保存，位址 0 放在最低位。提交前的实际导通、默认开关、共享池和通道检查直接查看这份值表，写入标记与值表分开。只有编码器按传输配置调整字节和位序，修改 `order` 不改变器件的位址。常驻缓存保留同一张只读位表，而非再展开一份位值。

外部 Rust 调用 `Device::configure` 和 `configure_indexed` 仍得到每位一个字节的 0、1 数组。`encode` 和 `encode_incremental` 仍要求此格式，首个非二值项会报错。用 [PIR 配置对照](../experiments/stage186/packed/README.md)分别测量两条路径，不用兼容接口的转换开销估算 CLI。

## 独立回读和性能判据

GitHub Actions 中执行[预登记命令](../experiments/stage191/README.md#复跑)。另在 Linux 宿主分别给普通版、静态 ORC 版运行：

```sh
python3 -B -m experiments.stage191 "$xumi"
```

[宿主校验器](../experiments/stage191/__main__.py)只把程序、运行库、设计和数据复制或挂载到隔离环境，按固定格式从实际 `image.bit` 恢复三帧，检查两处填充、每帧全部 101 字、逐项逻辑和流校验。用带正确流校验的坏镜像检验地址、填充、数据和纠错；单独翻转流校验。九档在本例具有相同的合法硬件和报文；另按[九档硬件判据](studies/fabric-profiles.md)检验取舍。

[位集和查表校验](../src/fabric/encode.rs)取代逐位搬运，仍分别核对来源覆盖和实际发送覆盖。实际协议对照用[四包两窗](../experiments/stage186/benchmark/README.md)，固定基线 `f2976c1e`，先核对布局、字节和旧协议独立回放。分看 `pack_write_ns`、`configure_write_ns` 与整程 `wall_ns`；前两者是同一探针到文件关闭的不同起点。保留 `encode_ns` 只作定位。没有两窗原始样本和独立解码，不认定提速或阶段通过。

## 公开判据复验

[校验记录](../experiments/stage191/evidence/53175711569/frames.json)来自 [Actions 53175711569](https://github.com/DreamZora/xumi/actions/runs/53175711569)，程序修订 `a84bf3c4`。九档均交付 2,847 字节。独立检查器分别拒绝长度、地址、纠错、数据、填充和流校验错误；器件侧检出第 8 位反写、字段溢出、第 9,656 位失去来源及省零缺少依据，恢复后通过。

[四款器件两窗对照](stage-186-bench.md)在 `066a4f58` 相对 `f2976c1e`，单 LUT 的编码至完整文件关闭节省 40.58%～59.33%。计入配置复查则节省 92.82%～97.97%。两项时间互相包含；这些旧协议结果不推断新协议、厂商或上板性能。

[重复来源帧对照](../experiments/stage191/span/README.md#独立读回与会话复测)在 `cf6cf980` 独立读取 624,470 字节。改变一行真值后，镜像仅在逻辑字节及其两个局部校验字节有差异。从编制包进入实际常驻命令，改稿与撤回各重组一个数据帧并保留其余 1,259 个块。旧的空帧遗漏、校验覆盖与错序问题均有独立反例，未按帧数折算性能。

[配置值直接按位存储](stage-186-packed.md)：对照已经使用导线分页的 `30ade7c0`，两族四组工作负载从复查到完整文件关闭节省 21.84%～41.00%。原来按位返回字节的接口仍可用，独立重编码与 PIR 实际交付完全相同。整条命令没有稳定提速。

[EG4 的局部复查](stage-197-tddata.md)按实际样本逐帧比较改表负载；[原脚未动时的改道](stage-194-eg4-pins.md)说明换脚引起的差分不能简单叠加。观察模型故意留白的外围与真实芯片的默认配置须分开。

## 校验按数据字还是按位平面计算

`bank` 除原有 `fields`、`records` 和 `ecc` 外，可以二选一增加以下字段。两种写法都以传输的实际字节为准，保持配置位址不变。用 `xumi device inspect DIR --image FILE --bit N` 检查输入和字节后，另查预期功能。[算例与反例](../experiments/stage191/word-checks.md)也覆盖非字节对齐的来源、重叠的来源和增量修改。

### 一次连续写入，校验每个字及其地址标签

```toml
[recipe.frames.bank.tagged_words]
tag_shift = 4
tag_bits = 3
setup = [{command=0x31, value=0x41627394}]
idle = [0x1234]
port = 0x47
count_prefix = 0x80000000
count_bits = 12
crc32c_header = 1
```

- 只用于 32 位字，不带逐条 `fields`。按 `bank.endian` 写出每一对 `command, value`，再写可选的 `idle` 字、`port`、字数头、帧数据、`crc32c_header` 和校验。字数头是 `count_prefix` 低 `count_bits` 位填入**含补帧和 ECC 的实发数据字数**。示例发送 6 个字时为 `0x80000006`。头尾开销共计最多 256 字节。
- 每个数据字先按低位到高位送入 32 位，再按相同顺序送入对应命令从 `tag_shift` 开始的 `tag_bits` 位。例中首个写值标签为 3，帧数据每个字标签为 4。CRC-32C 右移，初值和末异或均为 0；不将命令头、空操作或外层前后缀当作写值。

### 每条记录有自己的两种校验

```toml
[recipe.frames.bank.record_checks]
prefix_bytes = 3
first = [65]
last = [90]
gap_bytes = 2
crc16_modbus = true
plane_crc32 = {polynomial=0xf4acfb13, initial=1, zero_ranges=[[4,4]]}
```

首尾记录在定长前导左侧写 `first`、`last`，前导其余字节为零。之后依次为原 `fields`、帧内容、可选的平面校验、`gap_bytes` 个零、可选的 CRC16/MODBUS。前导、间隙分别最多 256 字节。只有一条记录时不要指定相互矛盾的标志。

- `plane_crc32` 仅对帧内容生效。按指定端序解释 32 位字，先遍历所有字的第 31 位，再遍历第 30 位，依次到第 0 位。按 `initial` 和指定的奇数生成多项式左移，结果按同一端序发送，不作末异或。`zero_ranges` 按**记录地址**递增给出闭区间，不可重叠；这些地址仍占 4 字节校验槽，槽值为零。
- `crc16_modbus` 从每条记录的第一个前导字节算到间隙末尾，包含任何前置校验，低字节先发。区末补帧不套用逐条记录的头尾。复用缓存时，只有来源不变且整份配方相同才能复用这条记录的完整字节。

# 一次换脚是否改对了整组配置？

在 [schema 2 器件描述](../../../../docs/stage-184-description.md)中，按站点指定触发条件。例中选到 `first` 就要清掉未用站点 `idle_A` 的第 7 位，并置位第 8 位。未选中时不写这三位，保留其他合法写入或默认值。

```toml
[[groups]]
name = "A"
triggers = ["first"]
members = [
    {site="first", bit=3219, value=true},
    {site="idle_A", bit=7, value=false},
    {site="idle_A", bit=8, value=true},
]
```

如果第 7 位属于控制行，在器件根 `resources` 加入 `"control_row"`，将对应成员改成 `{resource="control_row",bit=7,value=false}`。每项只能选 `site` 或 `resource`。后者不新增站点、占用或触发者。用 `xumi device inspect DIR --bit 7` 核对 `owners` 中的 `resource`、`group` 与 `triggers`，原来的站点成员仍查 `member`。

用 `xumi device check DIR` 先查成员、位址、字段宽度和覆盖。条件帧或裁零可能省略配置字节时，用器件根字段 `zero_reset` 给出硬件复位清零的依据。帧内 `reset=true` 只重置流校验。不要用条件帧代替组级要求。

按[完整示例](../../../../experiments/stage191/device.toml)在 `[recipe.frames.bank]` 给出帧长、字长、字节顺序、区末填充和地址序列。每条 `records` 的 `source` 是起始**位**址，连续取数时跳过 `ecc` 自动生成的校验字段。示例每帧 101 个 32 位字，扣除 13 位后取 3,219 个配置位。条件、裁零和普通帧的 `source=[起始位,字节数]` 不与 `bank` 混用。

连续地址可把示例前两条记录合成 `{region=0, address=0x1234, source=3219, repeat={count=2}}`。第二帧取位 6438，不取 6451；ECC 不占来源位。交错取数时分别给出正数 `address_step` 和 `stride_bits`。同一区内的段之间不填充。[检查编制包](../../../../docs/stage-191.md#连续的帧地址不必逐条计算)应仍有三条记录。

从仓库根执行：

```sh
d=experiments/stage191
xumi implement "$d/timed.xum" --pins "$d/pins.json" --device-data "$d" --out frames
```

`frames/image.bit` 应为 2,847 字节。首帧字 50 为 `0x0320`，第二帧全零但必须存在。用引脚表副本把 `a` 从 1 改为 4，换新输出目录；第三帧字 0 应由 `0x376` 变为 `0x0f6`，四种输入仍输出异或。按[帧次序和解码方法](../../../../docs/stage-191.md)核对实际字节，别把测试用引脚当实板约束。

## 需要在局部校验之外写长度吗？

普通帧若按 CRC-16/MODBUS 低字节在前校验，设 `[recipe]` 下的 `crc="modbus"`。例如 `{reset=true,data=[49,50,51,52,53,54,55,56,57],checksum=true}` 应在九个字节后发 `37 4b`。独立命令各自 `reset=true`，否则沿用上帧状态。若要让尾部零也计入本次校验，写在 `data` 内或用[下一帧追加校验](../../../../docs/stage-191-modbus.md)；`zero_pad` 在本帧校验之后。逐记录的 `crc16_modbus` 独立于普通帧。

`length` 在块内写负载的字节数；`[recipe]` 的 `block_length=2` 则在每个实发块前写两字节大端**位数**，覆盖整块但不含长度本身。`crc="umts"` 选择初值 0 的局部校验，帧用 `reset=true` 重新开始。`zero_pad=4` 在尾部加四个零字节，计入位数和扫描预算。

[完整数据](../../../../experiments/stage191/blocks/device.toml)的 `header` 按顺序组合 `{text="lane:"}` 和 `{crc32_mpeg2="blocks"}` 或 `{crc32_mpeg2="transfer"}`。两种校验都输出低位在前的 32 位二进制文本，只有后者把外部长度也计入。文件头不参与校验。

```sh
d=experiments/stage184/description/examples
xumi implement "$d/demo.xum" --pins "$d/pins.json" --device-data experiments/stage191/blocks --out blocks
```

按[字节预期](../../../../docs/stage-191.md#区分负载长度外部块长与文件头校验)核对 `blocks/image.bit`：共 1,260 字节，四块分别为 16、56、32、9,296 位。第一处局部校验跨块覆盖 `53 13 6e`。示例是数字夹具，不用于烧写。

## 等长数据需要分别写长度和校验

在 `[[recipe.frames]]` 里给 `source` 配 `repeat`。例如以下三帧各取两字节，起始位为 4、24、44。未被这三段覆盖的位仍需其他来源。

```toml
[[recipe.frames]]
source = [4, 2]
repeat = {count=3, stride_bits=20}
reset = true
checksum = true
```

`count` 包括第一帧。连续取数时省略 `stride_bits`。只移动来源，`when` 的位址固定；`reset` 在每次实际发送前生效。首帧须续算命令时把首帧单列。[长帧示例](../../../../experiments/stage191/span/README.md)用三条声明输出一个命令和 1,259 个数据块，合成镜像第 312,233 字节（零起）为 `6e`。独立封装每帧用 `repeat`，整组只写一次长度则用 `bank`。

位址按逻辑位计，不必按编译器内部字节布局重排。改传输位序后，先用 `device inspect DIR --bit 0` 核对原站点和参数，再按 `recipe.order` 查输出字节；[独立位图接口](../../../../docs/stage-191.md#从已复查的位表到传输)仍使用每位一个字节的 0 或 1。

## 从实发字节验证地址和两层校验

整段共享一次校验用 [`bank.tagged_words`](../../../../docs/stage-191.md#一次连续写入校验每个字及其地址标签)。`port=0x47, tag_shift=4, tag_bits=3` 的数据标签是 4。字数含区末补帧，不含头。若每个记录都独立校验，用 [`bank.record_checks`](../../../../docs/stage-191.md#每条记录有自己的两种校验)：`plane_crc32` 先读所有字的最高位；`crc16_modbus=true` 再覆盖前导、数据、平面校验及间隙。`zero_ranges=[[4,4]]` 保留地址 4 的四字节校验槽并填零，不能删列。两者不要混用。

先跑 `xumi device check DIR`，用 `xumi device inspect DIR --image FILE --bit 0` 从交付复查。实际传输按[独立算例](../../../../experiments/stage191/words.py)核对；若只是改一位，要同时查相应校验和相邻记录，不能只查文件长度。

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

组内的 `triggers` 用站点名，任一触发站点被选中时，所有 `members` 的 `{site,bit,value}` 生效。成员可以有多个绝对位址。一组内每个地址只声明一次；成员和触发者必须存在，触发者须是成员。未触发的组不要求任何位值。普通真值参数的 0 仍按参数位映射写入，不改成“不写”。

[编制器](../src/fabric/description/groups.rs)将组内要求并入各触发站点的固定写集合，以便放置、搜索撤销与配置复查都看到同样的要求。重复同值合并，和触发站点自己的可编程字段重叠或对同一触发者提出相反要求时拒绝；不同触发者之间的冲突取决于实际选址。展开写入和局部表共用字段预算。`report.json` 的 `device_bindings.groups` 保留组名与成员。

## 帧长、纠错和发送次序

[原帧语法](../experiments/fabric/encoding.md)继续支持连续块、条件、裁零和两种 CRC。具名描述的 `requires` 可列 `groups`、`frames`。schema 2 中，有 `source` 且使用 `when` 或 `trim` 时须以根字段 `zero_reset` 标明硬件复位到零的依据。工具检查声明存在且非空；内容须由器件作者核实。CRC 的 `reset=true` 不是硬件复位。schema 1 仍按原包合同读取。

一个 `[[recipe.frames]]` 里的 `bank` 代替 `source`，不可再指定 `source`、`when` 或 `trim`。原有静态 `data` 在帧组之前，外层长度计算整个负载。前缀、头部校验、负载校验和尾部顺序不变。

1. `frame_bytes` 必须是 `word_bytes` 的正整数倍。`records` 依给定顺序发送；每条的 `region`、`address` 是区号和区内地址，二元组在同一帧组中唯一。`source` 是该帧第一个配置位的**位址**。不按物理地址重排。
2. 可选 `fields` 的每项给出 `field`、正数 `bytes` 与 `endian="big"` 或 `"little"`。按列出次序写区号 `region`、地址 `address`、帧数据字节数 `length` 或字数 `words`。数据长度不含头和填充。字段不得截断，每头总长最多 256 字节。
3. 不声明 `ecc` 时取满一帧配置。声明时，先在物理位 `at` 处留出校验字段，配置位按地址递增填入其余位置。用扩展汉明码，`runs` 逐段给出物理位数 `bits` 和起始校验矩阵列号 `column`，包括校验字段所占的位置。列号为递增的 32 位无符号数，0 和二次幂留给校验位，各段不能交叠或跨过保留列号。段长总和必须等于一帧位数。
4. 设最大列号占 k 位。对值为 1 的数据位异或对应列号，结果低位在前放进 k 位校验字段，再补 1 位使全帧具有偶数个 1。每帧独立计算。示例 k=12，`at=1600`，每个 101 字帧从源取 3,219 位。首帧仅将字 0 的最低位置为 1，列号 `0x320` 有三个 1，总奇偶位为 0，所以字 50 的低 13 位应为 `0x0320`。另见[公开算法与手算](studies/fabric-formats.md#从配置特征到真实镜像还差什么)。
5. `recipe.order` 决定每字节内物理位 0 的权重，`bank.endian` 决定每个字的低地址字节先发（`little`）或后发（`big`）。相邻区域变化处及最后一条后，补 `padding` 个全零帧，不带头。流校验按实际字节顺序包含填充。扫描预算也计入头、纠错和填充位。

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

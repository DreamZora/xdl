# 190 · 从同钟 RAM 合同选择物理模式

[公开题和复跑入口](../experiments/stage190/storage/README.md) · [器件描述](stage-184-description.md) · [读写语义](storage.md#ram-端口与冲突)

在 `device.toml` 的 schema 2 中使用 `role = "memory"`。下面的例子用两个 4 行 × 2 位的物理银行，
共同保存 [4 行 × 4 位有符号字](../experiments/stage190/storage/examples/tensor.xum)。
每个银行有自己的初始内容和数据线；两个银行使用同一个读地址、写地址、时钟和使能。
硬块传递的是位，补码符号位与其余位接受相同的掩码规则，不作算术扩展。

```toml
[modes.plain]
role = "memory"
depth = 4
width = 2
behavior = "read_old"
ports = {type="split", read_clock="tick", write_clock="commit", read_enable="fetch", read_address=["row","col"], write_address=["left","right"]}
write_enable = "store"
write_active_high = true
data = ["u","v"]
output = ["x","y"]
mask = {active_high=true, pins=["s","t"]}
init = {offsets=[7,3,6,2,5,1,4,0]}
```

## 同址时交付什么

| `behavior` | 端口 | 时钟和冲突保证 |
| --- | --- | --- |
| `read_old` | `split` | 同一上升沿读写，同址读出写前数据 |
| `read_new` | `split` | 同一上升沿读写，同址读出掩码合并后的完整字，零掩码不改数据 |
| `collision_undefined` | `split` | 同一上升沿读写同一写字时不保证读值。只有能证明不会碰撞，才可实现读旧或读新 |
| `falling_write` | `split` | 上升沿读旧并由外部触发器采样写事务，下降沿才写入。不能用作读新 |
| `shared_hold` | `shared` | 共享地址和时钟，写入时保持上一次读结果。只有可证明地址相同、读写请求互斥，才能代替同步读旧或读新 |

`shared` 使用 `ports = {type="shared", clock="beat", address=["a","b"], enable="open"}`。
此时 `enable` 是读或写请求，`write_enable` 选择写操作。可用 `read_old(weights, addr, re & !we)`
配 `write weights(addr, d, we, mask)`；如果读条件改成 `re`，单口不再适用。
`split` 有两个物理时钟脚，必须都接到同一逻辑时钟。所有模式禁止读时保持输出；复位不改数组，
由可见输出的有效位清零并抑制新写。深度不是二次幂或为 1 时，越界写无效，发起的越界读返回零。

反沿写要求时钟从低开始。接受后改变输入或复位、停在高电平，都不能取消该次写入。
动态地址、使能、数据和掩码各位都要捕获；位宽切片间共用写地址和使能的捕获结果。
物理写侧建立预算只到下一下降沿，缺少负沿数据不能拿正沿替代。见
[原始读回偏差](stage-175.md#回读必须从镜像开始)。

### 共用使能与独立方向

若端口只在 `en` 有效时执行命令，不必为它额外生成读写选择表。用[共享端口示例](../experiments/stage190/storage/enabled/README.md)
中的源代码表示：

```xumi
port saved = read_old(rows, addr, en & !we)
write rows(addr, data, en & we)
```

具名器件使用 `shared_hold` 时，映射器先验同址、互斥，再对**有效**读写请求的共同两输入边界逐行核对。
只有全部四行都等价于端口行为才尝试直连。上例中高有效写脚接 `we`，使能脚接 `en`。
`en=0` 时即使 `we=1` 也不写；`en=1,we=1` 时更新数组，输出保持。低有效模式按实际极性核对。
额外复位、地址或业务条件不能被忽略。存在共享输入不等于可以把它直接作为使能。

在 `report.json` 查 `mapping` 中的 `-shared-enable`，核对 `circuit.json` 的 EN、WE 实际来源和已用资源。
原门控接法仍参与布局和布线选择；直连无路时可用原接法。此优化不添加状态，不改旧包。
该例只能对照单块初始化报文和控制行为；物理时序、上板读写和整片配置仍需各自证据。

### 跨口碰撞时读值未知

当器件只保证不同写字间可并行读写，在包中声明 `behavior = "collision_undefined"`。
[直连示例](../experiments/stage190/storage/noncolliding/split.xum)以 `re` 读、以 `!re` 写。
同一根线直接驱动高有效读使能和低有效写使能。另一种合法情况是使能可以同时有效，
但源电路已经在写口用 `we & (wr != rd)` 排除了同址。两种情况下，源语言的
`read_old`、`read_new` 预期相同，解释器与 RTL 均无需改动。

- 比较的是整个写字的行号。18 位写、9 位读时，窄地址 0 和 1 都与写行 0 重合。
  若用 `rd: uint[10]` 寻址，比较对象是 `slice(rd, 9, 1)`，而不是 `slice(rd, 8, 0)`。
- 综合在复位和地址范围检查之后，按有效请求判断能否证明「读、写、行号相等」不可能同时成立。
  逐位掩码不算端口使能。只写另一半或零掩码都不能保证同址读取安全。
- 证明只使用源电路已有逻辑，不替工程增加仲裁或屏蔽写入。若布尔化简与反推不能排除碰撞，
  此模式不得参与后续选择。若无其他可用模式，报告 `cannot exclude same-word collision`。
  这不等于已找出碰撞轨迹。不能用该声明描述独立时钟的碰撞窗口。

## 描述和代价

- `depth`、`width` 为正数。地址宽度为 `max(1, ceil(log2(depth)))`。地址、数据、输出和逐位掩码
  的脚序均从最低位开始。物理脚名在模式内唯一；站点按脚名连接导体。
- `write_active_high` 必填。`mask.active_high` 表示该电平允许写入对应位；无 `mask` 的块只能整字写。
  物理低有效控制产生实际反相代价。声明低有效而器件没有足够逻辑资源时，不能仍按高有效接线。
- 有初值的模式按地址升序、字内低位在前；`init.start` 给出连续位起点，`init.offsets` 允许任意独立排列，
  两者恰选一个。`init.invert = true` 表示配置位与数据位相反。物理位址为站点 `base` 加偏移。
  缺初值、重复位址、与固定设置重合或越界不能出图。
- 不写入数组初值的模式显式给 `init = {power_up="unknown"}`，不能再设 `base`、
  `start`、`offsets`、`repeat` 或 `invert`。存储单元不携带初值位，固定模式写入和接线仍须验证。
  仅在源 RAM 没有声明初值时匹配，`circuit.json` 中模式以 `:power-up-unknown` 结尾。
  引用的文件缺失仍是错误，不能换成未知模式。[两银行回放](../experiments/stage190/storage/power-up.md)
  按位保留局部写后仍未确定的部分，区分单字节控制字和显式全零的三字节配置。
- 位序重复时只写一组。例如 `init = {start=0, repeat=[8,7,6,5,4,3,2,1,0]}`
  把连续九位倒排，下一组起点加九。对[512 × 18 位初值](../experiments/stage191/initialization/README.md)，
  只需九个偏移而非 9,216 个。长度为 n 的排列必须恰好包含 0 到 n−1；n 必须整除总位数。
  按连续的逻辑位计数，不在字或字节边界重启。只能配合 `start`，不能再给 `offsets`。
- 位、行和帧的顺序分别变化时，用 [`init.axes`](../experiments/stage191/initialization/axes.md)。
  每个轴给相对位移表 `{offsets=[…]}` 或等距位置 `{count=…,stride=…}`。
  按逻辑位号从左到右依次取余并整除轴长，物理位号为 `base + start` 加各轴对应的位移。
  每轴至少两个位置，乘积恰好等于总位数。允许留洞或非零起点，禁止跨轴累加后同址、
  越界或整型溢出。仍支持 `invert`，不与顶层 `offsets`、`repeat` 或未知上电组合。
- 综合只按相同深度、相同字宽或等宽精确分片构造候选。例如 66 位可拆成两个 33 位，
  65 位不能借此补一位。同一签名的不同站点仍由布局按资源、布线、共享配置和时序重选。
  多个 RAM 的模式组合最多搜索 64 份，超过时报搜索预算不足。没有自动跨时钟、深度级联或 ROM 映射。
- `arcs` 的 `setup` 从物理输入脚连到采样该脚的时钟，`tcq` 从读钟连到数据输出；
  多场景表还需保持时间和每个接收时钟脚的脉宽。完整写法见
  [器件夹具](../experiments/stage190/storage/device.toml)。

## 宽写窄读

给 `split` 的 `read_old` 或 `collision_undefined` 存储块加可选的 `read_width`。不填时读写等宽，原有地址、签名和初值不变。
[512×18 写、1024×9 读](../experiments/stage190/storage/asymmetric/device.toml)的声明用
`width = 18`、`depth = 512`、`read_width = 9`。读口有 10 位地址，写口只有 9 位；
数据和掩码仍各 18 位。无需新语法，[电路](../experiments/stage190/storage/asymmetric/split.xum)保留原来的
18 位读结果和选择寄存器：

```xumi
reg lane: bit
ram rows: uint[18] depth 512 init DATA
port sample = read_old(rows, slice(rd, 9, 1), re)
write rows(wr, d, we, mask)
next lane = re ? bit_at(rd, 0) : lane
drive q = lane ? slice(sample, 17, 9) : slice(sample, 8, 0)
```

- 写宽必须是读宽的 2 的幂倍。每行的分量按最低位到最高位排列，读地址最低几位选分量，
  其余位选行。读地址脚数按 `depth × width / read_width` 个窄字计算；不补齐、不丢位。
  不能把 18→9 的声明改成 18→8。写字的掩码、初始化和复位优先级与等宽实现相同。
- 映射器逐层核对相邻等长切片、低位先选、同域同沿及使能和停读保持。
  四分量时，第一级用寄存器位 0 在相邻两字间选，第二级用位 1 在两组间选。
  硬块在读沿采样选择寄存器的更新值，不取旧寄存器值。另有消费者的选择寄存器仍保留。
- 若原始宽读结果或选择树中间值还有其他用途、两侧使能不一致、切片换序，不能用窄读块替代。
  可用等宽实现仍参与选取。窄读要求整行对应一个块，不与等宽分银行组合。
  这只是物理映射候选，不改变解释器或 RTL 的读写模型。

[公开题](../experiments/stage190/storage/asymmetric/README.md)和[隔离交付检查](../experiments/through197/kits/README.md#异宽存储)
使用合成器件。DS300 v3.9.8 第 12 页指出跨两口同址一写一读时读值未知；
第 18 页的异宽组合表不能证明同址读旧，也不能代替逐位写掩码的证据。

## 证据边界

上述夹具使用合成时序和固定连线。字节回放验证银行初始化、同址冲突和路径选择，不证明
[EG4](studies/fabric-eg4-yadan.md#让真实物理结构决定选择) 的 32 Kbit B 口写极性、
异步读分布式 RAM 或异宽 18 位写、9 位读的器件模型。缺独立模型或实测依据时不启用争议模式。

[Actions 53172948862](https://github.com/DreamZora/xumi/actions/runs/53172948862/job/164659025820)
在 `31af8523` 暴露了两处首差。互斥单口误拒 `re & !we`：保留门边界时，
直接合并读写使能需要同时展开 `re`、`!we` 和 `we`，超过二输入切割。
现对同时有效的假设逐门反推，只传播所有匹配行都要求的输入值。
推出矛盾才证明互斥；改成 `re | !we` 仍会冲突。反沿写判例则在解析具名域时中止，
已改用 `rst: reset` 和 `reset sync high(rst)`，原有写入沿、暂停和复位判据不变。

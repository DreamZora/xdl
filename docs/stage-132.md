# 第 132 阶段　怎样选择存储端口

**先定同一沿必须完成几次写，再选存储结构。** 一张 256 × 16 表在 HX8K 上，允许一个写者重试时，两块 RAM 足够；要让两个写者在同一沿更新不同地址或不同字节，实测用四块 RAM，另加每字节一位的归属表。完成同一批写请求，后者少等 417 拍，多用 2,365 个 LC。[逐脚记录](../experiments/stage132/physical/README.md)同时检查了授权、物理写入和读回。

```sh
xumi=target/release/xumi
d=experiments/stage132
"$xumi" memory "$d/physical/arbitrated.xum"
"$xumi" memory "$d/physical/dual_port.xum"
"$xumi" "$d/physical/dual_port.xum" --events "$d/physical/dual_port.jsonl"
```

原生 `xumi memory FILE` 按实际展开的实例输出 `xumi-memory-v1` JSON。参数、库根、镜像和锁与编译使用同一套输入。`banks` 给出路径、声明位置、类型、布局、深度、每个端口的时钟和复位、读模式、延迟和掩码宽度。`shared_write_buses` 只列同域同尺寸、沿别名追到同一写地址、数据、使能和掩码的组；不证明两个不同表达式等价，也不保证未初始化的字相等。`ram_bits` 和 `rom_bits` 统计声明位数，读结果寄存器与普通寄存器分列。这里看到的是 RAM 本身的读模式，模块外另接的旁路、仲裁和选择逻辑应连同调用者一起检查。实际块数和写沿要查目标网表。

## 类型留到读写边界

`ram` 和 `rom` 可以存 `bit`、`uint[W]`、`sint[W]`、具名记录、数组、枚举或显式传入的类型。写入按声明类型检查，读取保留同一类型；镜像给出原始位型，枚举保留码仍需 `enum_valid`。位掩码始终是等宽 `uint`，1 表示改写；存 `bit` 时也用 `uint[1]` 掩码。部分写入可以改变字段或产生保留码，需要调用者保证掩码符合协议。

[路由表](../experiments/stage132/routing.xum)的 `Route` 含有效位、目的端和带符号的信用值。下面是[通用表](../experiments/stage132/lib/trial/typed_table.xum)的同步块，不需要知道任何字段：

```xumi
sync rising(clk) reset high(rst) {
    ram entries: T depth D
    port word = read_new(entries, ra, re)
    write entries(wa, wd, we, mask)
    drive q = word
}
```

[六拍例](../experiments/stage132/README.md)将信用从 +5 改成 −8，同拍只更新低四位，目的端不变。用 `pack(wd)` 替换 `wd` 或传入同宽异名记录，在写入点报 `E_TYPE`。原来先打包再写入的方式不能在这里识别这类错误。[独立配额表修改](../experiments/stage132/hold/README.md)中，两种写法首稿各通过 619 拍；只换输入类型时，仅具名版拒绝。两版通用硬件代价相同，价值在于少一次手拆读结果及更早定位误接。

## 读写冲突与两路时钟

每个原生 RAM 有一个读口、一个独立写口。写域由声明所在的同步块决定；写地址、数据、使能和掩码都属于该域。已知地址越界时读零、写忽略，没有镜像的未写位保持未知。同步读在本域有效读沿后给出结果，停读保持。同步复位只清本域读输出或禁止本域写入，不清空存储。

| 读方式 | 同址处理 | 适用范围 |
| --- | --- | --- |
| `read_old` | 读写前的字 | 同域同步读 |
| `read_new` | 取新数据选中的位，其他位取旧值 | 同域同步读，旁路代价另查 |
| `read_now` | 无读寄存器或读使能，随地址和存储内容变化 | 普通 RAM 不允许借此直接跨域 |
| `read_disjoint` | 有效读写在同一事件命中同一行，解释器在提交前报 `E_RAM_COLLISION` | 同域或两个独立域的 RAM，各用单一有效沿、同步复位或无复位 |

[8 位采集、16 位回放](../experiments/stage132/dual_capture.xum)在写域按地址最低位选半字，读域用 `port pair = read_disjoint(pairs, ra, re)` 取整行。跨域换成 `read_old` 或将对端信号当作本端使能报 `E_CDC`。普通 Xumi 无法用一个同域 RAM 加跨域组合线替代两个本地采样口；异步 FIFO 又限定了访问顺序，不适合随机访问表。

```sh
"$xumi" "$d/dual_capture.xum" --events "$d/dual_capture.jsonl"
"$xumi" memory "$d/coefficients.xum"
```

最后一个事件读行 17 并尝试写地址 34，写掩码为零，正常读得 0xCDAB。把最后一行掩码改成 1 就会报错。失败不会提交任何其他状态，也不会消耗该沿；[层次回归](../tests/storage_ports.rs)在同一时钟电平重试，另验读复位时写仍生效、写复位时读仍生效。反向例[滤波系数](../experiments/stage132/coefficients.xum)将两个带符号系数整行写入，由独立下降沿逐项读取，停读时锁住分量选择。540 个事件里有 91 次有效并发访问。

**独立时钟没有通用的同址读值保证。** 同时沿检查不覆盖相邻沿的器件碰撞窗口，不在硬件里插入互斥或仲裁。工程必须交接地址或页的所有权。实际宏即使在读复位时也可能采样，不能把输出清零当作物理互斥。两路写时钟互相独立的双写不在此合同内。

## 按访问方式选择结构

| 需求 | 入口 | 代价和约束 |
| --- | --- | --- |
| 多个独立地址同时读，至多一写 | [正式 `std.memory.multi_read`](stage-119.md) | 每读口一份副本；读新旁路另加每路 2W 位声明状态 |
| 窄写宽读或宽写窄读 | 试用 [`wide_read`](../experiments/stage132/lib/trial/wide_read.xum)、[`wide_write`](../experiments/stage132/lib/trial/wide_write.xum) | 每行 N 个 W 位分量；`BANKS` 必须整除 N，不复制整表 |
| 两个写者可重试 | [轮转仲裁](../experiments/stage132/physical/arbitrated.xum) | 每拍最多一写，未获准者保留请求 |
| 两口各自可读写，必须同时推进 | [同钟双口](../experiments/stage132/physical/dual_port.xum) | 每写者两份副本，逐字节记录最新写者；同址掩码相交拒绝两笔，不相交允许合并 |
| 优先用原生双写硬宏 | [外部 XC7 RTL](../experiments/stage132/physical/macro/README.md) | 仅此 RTL 推断一块 RAMB18E1；原版模型是黑盒，第 3 拍读回失败，不计物理通过 |

[试用库](../experiments/stage132/lib/trial/ports.xum)用 `--library-root experiments/stage132/lib --library-root stdlib` 显式接入。`wa`、`ra` 都是行号；`lane` 只给窄口选分量，0 指低位。无效分量的写忽略、读返回零。同步高复位，停读保持上次分量及数据。每行 N×W 位，共 D 行。每个银行调用一例单读 `std.memory.multi_read`，`POLICY=1` 读旧，2 读新。窄读另有 `$uint_bits(N-1)` 位选择寄存器，分银行不增加独立地址数。

[行缓存](../experiments/stage132/line_cache.xum)把 5 位像素写入 15 位行，[DMA](../experiments/stage132/dma.xum)将 24 位总线写入的数据按 8 位读出。两者都是三行，分别测试单银行及三银行。两种划分的 SV 经 Yosys 0.52 `synth -flatten -noabc` 在相同策略下成本相同。按「触发器位 / 组合单元 / 最长组合级数」，行缓存读旧 **60 / 136 / 5**，读新 **80 / 218 / 6**；DMA 读旧 **98 / 208 / 5**，读新 **146 / 335 / 6**。这些是小表通用逻辑结果，不推断大表硬 RAM 数量。

## 物理结果改变了哪些选择

- **考虑写入延迟和冲突类型。** 同一批 1,154 笔逻辑写，HX8K-CT256 双口 1,012 拍、4 块 RAM、2,493 LC，仲裁 1,429 拍、2 块 RAM、128 LC。双口有 473 拍接收两笔，其中 272 拍同址字节互补；56 拍重叠写整对拒绝。两种布局都是每笔写在下一沿更新两份副本，按实际引脚各核实 2,308 次。内部建立估计分别为 105.742 和 229.095 MHz；同样按 25 MHz 运行，才可按拍数直接比较等待。
- **停读不省副本。** [另一个保留工程](../experiments/stage132/hold/README.md)同时支持 16 位采集、8 位修补和两个 8 位读者。两个独立游标用 2 块 RAM、211 LC；把一个输出静态固定为零，才降到 1 块和 145 LC。每块均查到 439 次实际写，而非按含零掩码的 546 次授权计数。
- **混宽不等于异宽宏。** [双钟采集](../experiments/stage132/device/README.md)在同一器件上用一块 256×16 宏，外围选写掩码，字级网表布局后为 39 LC。1,041 次写均在接受沿落地；宏读 1,046 次，比逻辑读多两次复位沿。直接门图展开为触发器，需 12,154 / 7,680 LC，无法放置。错接写钟后事件 1,028 首差。此例没有内部同域路径，不报 Fmax。

上述器件数字回放固定种子 41，使用原始模型。没有推断异步碰撞窗口、保持、板级 I/O 或实板签核。

## 验收范围

**补验后，开发版正式采用具名记录字的读写身份检查和独立时钟的单写单读 `read_disjoint`。** 两项分别通过四轮。用 `xumi memory FILE --check CONTRACT.json` 对照[独立端口合同](stage-132-contract.md)，能发现保持位宽的布局或采样沿变化。

| 原缺口 | 新保留题（预登记 → 冻结 → 结果） | 通过范围与判错方法 |
| --- | --- | --- |
| [记录字](stage-132-inventory.md) | 库位表 `84de436e` → `3340e76e` → `e38c01cd` | 深度 5、8 共 745 拍。另一种同宽记录写入时报 `E_TYPE`，单纯用位串则漏检。外部位序仍按合同核对 |
| [独立时钟](stage-132-score.md) | 乐谱缓存 `bf8c9ef2` → `3340e76e` → `aabcc85f` | 9、13 位各 565 个事件，逐笔核对 145、135 次有效写入。停钟、单侧复位、同事件同址拒绝与恢复通过。实际器件的碰撞窗口仍由工程保证 |

两份报告分别列出最小反例、跨领域对照、保留题和原独立作答复验。保留题使用解释器和四种输出综合前后结果。多写策略不随本次语义验收自动进入标准库。

### 第 136 阶段交付时的证据

[预登记](../experiments/through136/README.md)修订 `8f665307`，类型和双钟语义冻结点 `e4d88b48`，端口报告和跨域定位 `71af9ffb`，补齐单比特读写 `6920771d`。[公开复测](../experiments/stage132/README.md)覆盖 11 档共 5,968 个事件，每档独立核对解释器和四种输出综合前后结果。隔离环境中实跑 `memory`、`--sim`、`--events`、四种输出，并检查分银行 1 → 3 → 非法 2 → 1 的常驻修改与冷编译。第 131 阶段类型实参 `0ff6efc2` 同时接入后，[单比特泛型表](../experiments/stage132/bitstore.xum)与直接声明在 538 个事件及通用综合成本上一致。

当时 [F11](language-feedback.md) 的类型检查和独立时钟是开发版语言候选；混宽和双写策略是显式试用组件，未进正式标准库。第三轮两种宽度的采集回放验证了宽写窄读、复制和禁用，第四轮配额表验证了具名存储。[双页校正表](../experiments/stage132/ownership/README.md)在冻结后追加，独立修改的 Xumi 与外部 SV 两份首稿均通过，综合后按写选通逐字核对 8 位和 16 位两版的 150、274 字节。此项不计入预登记的第三轮。仅凭当时的证据不能正式收录这两项语义。补验结果见[验收范围](#验收范围)，后续混宽与双写结构改用[原生生成器](stage-138.md)。

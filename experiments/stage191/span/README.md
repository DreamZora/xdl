# 一次声明大量等长块，每一块仍独立发送

2027-01-01 · Xumi 0.1.0-alpha.1 · 基线 `95c5cc45480efb9d75f66c1c9179ce6392332f33ed1a64d4c29e62232ae3bc48` · [191 的原验收条件](../../../docs/roadmap.md#让描述覆盖异构资源)

## 预登记：少写 1,257 份相同声明，不能少发一帧

基线 `[recipe.frames.bank]` 把多条记录装进**一个**传输块。按[公开传输观察](../../../docs/stage-197-frames.md#哪些字节参加校验)，有的协议要求每条独立前置位长、计算局部校验、填充。原普通帧能逐个表达，但需要手工同步起点、数量及一千多份共同参数。这里在具名包的 `source=[起始位,字节数]` 帧附加 `repeat={count=总数}`，默认连续，另可写 `stride_bits`。原程序应拒绝此未知字段。数据编制时展开为已有独立帧，不修改旧 JSON、编制包版本、外部 Rust 接口或编码器的覆盖与缓存规则。

- [Project Tang 1d8b3c90 的读取器](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Bitstream.cpp#L506-L537)在第一帧携入校验状态，之后清零。[未合入的 #7](https://github.com/mmicko/prjtang/pull/7)记录 TD 5.6.5 旧写入器丢失部分块，补写后仍有命令及排序差别；其往返小程序未随提议提交。不采用该写入器或把往返当依据。独立按字节顺序验每一帧，另以有效校验但内容或顺序错误的输入反查行为。
- [PIR 的省零与字段遗漏反例](../../../docs/studies/pir-regressions.md)适用于每个展开项。非条件全零帧也必须发送。给出缺少清零依据的条件或裁零要被拒绝；拼错步长不能按默认连续处理。保留原始 [101 字纠错和组级配置](../README.md)判据。

## 不依赖生产结果的预期

1. 合成器件使用[三脚逻辑](../../stage184/description/README.md)，**不是实物器件数据**。借用块几何和首块校验范围，仅发四字节 `ec f0 04 eb` 及 1,259 个主帧，不发同步、外围、存储初始化或任何下载指令。每帧 488 字节，合成配置位数 1,259 × 3,904 = 4,915,136。所有未用位在本数字模型中明确定义为零；不将其解释为真实器件默认值。首帧设置位 0，末帧设置最后一位，中间第 629 帧（零起）第 241 字节为唯一逻辑内容。
2. 两字节大端位长依次为 `00 20`、1,259 个 `0f 70`。每帧局部 CRC-16/UMTS 两字节，大端，尾填四个零；首帧仅在负载之前加上四字节命令计算，其他帧仅包含自己的负载。合计 6 + 1,259 × 496 = **624,470 字节**。独立复算每一帧且检查所有未用位置；第 629 帧从文件偏移 311,990 开始。
3. 异或改成 `a & !b` 仅在输入 `a=0,b=1` 由 1 变 0，镜像逻辑字节由 `6e` 变 `4e`。除该帧校验外全文件不变，撤回后逐字节恢复。常驻编码应只重算第 630 项（含前导命令，从零计），复用其余 1,259 项，并与干净重建相同。中间全零帧丢失、错误位长、首帧不带命令校验、破坏末帧校验、尾零非零及合法校验的错误逻辑均应检出。
4. 另用 50 位、单字节源、步长 17 位交错取数，验证非字节对齐、间隙必须由其他来源完整覆盖；改一位只应影响实际取到它的帧。条件按原绝对区间判断；跨块延续 CRC 时不许因复用跳过重算。缺源、零次数或步长、越界、算术溢出、重复体积超限、单帧长度溢出或未覆盖位一律在交付前失败；恢复后在原拒绝的位置重新交付。受测普通帧的原规范序列化与旧失败优先级仍适用。
5. GitHub Actions 手动 `validation=pir` 复验编制、缓存、镜像及失败恢复，`physical-kits` 另用普通与静态 ORC 两套解包程序。生产不挂载仓库或解释器。仅对合成配置字节作传输结论，不作 EG4 上板、整片映射或厂家性能结论。

## 从仓库根复跑

使用已有的 `xumi`，指定两个空闲输出位置。手动 GitHub Actions 选 `validation=pir`，检查 `fabric_frame_cache` 与 `profile-replay/frames.json` 的 `span`；`physical-kits` 检查两个 `models/*/report.json` 的 `frames.span`。原始来源与各个反例见[独立读回](./__init__.py)。

```sh
d=experiments/stage184/description/examples
xumi device compile experiments/stage191/span --out target/span-pack
xumi implement "$d/demo.xum" --pins "$d/pins.json" --device-data target/span-pack --out target/span-run
od -An -tx1 -j 312233 -N1 target/span-run/image.bit
```

该字节应为 `6e`。普通的 `device check` 和 `implement` 可直接读[三条声明](device.toml)，编制包仅用于独立交接。全部命令均不需要输入生成器或外部 EDA。

[首轮 53210515707](https://github.com/DreamZora/xumi/actions/runs/53210515707/job/164778065305) 在 `f7a316ff` 因提前移走配方导致后续通道检查不能再借用完整器件（E0382）。只转移已消费的帧表和头字段，保留原来的通道检查、错误次序和对照修订。另在[实际会话中](../../../tests/fabric_incremental.rs)只交编制包，在没有原 TOML 的新入口用同一份设计改一行真值，再与重新启动的交付字节比较。

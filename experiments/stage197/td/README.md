# EG4S20NG88 原厂对照：从每个传输块验到最后一帧

基线 `a11470cf`。只核对[上一轮离线 TD 复验](../../../docs/stage-197-td.md#启用同步器保护后的复验)中已归档的自有 `design.bit`。只读原件，工作结果单独放在私有目录中。此处不是 Xumi 的位流生成器，不提供下载或烧写功能。

## 复查前登记

- 原件标识 `20270101-066b90fb`。TD 2026.2_SP1（6.2.3.218141）、EG4S20NG88、NA，手写灯、导出灯、串口各四种策略、种子 1/7/41，预期共 36 份。按原目录逐份核对，不能用一个成功样本代替整组。灯应为 629,639 字节，串口应为 629,641 字节。分开核算头部、块长字、命令、主帧、校验和填充，不能从文件长度推出帧数。
- 按 Project Tang [格式说明](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/docs/architecture/bitstream_format.rst#L5-L66)与[读取实现](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Bitstream.cpp#L291-L368)独立检查起始标记和逐块大端位长。只在块边界解析命令，不在数据内搜索标记。先做只读清点；旧文档与新工具的差异逐项留下，不用未知块补齐预测长度。
- [料号表](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L32-L45)给定 ID `06014c35`；[寄存器与帧结构](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Bitstream.cpp#L421-L539)给出 C7 的帧数与每帧字节数、C8 的存储帧尺寸、EC 的实际主帧数。主帧 1,259 × 488 字节；按从 0 开始的序号，末帧应为 1,258。首帧校验覆盖 EC 头和负载，后续帧逐份重置。普通命令按内部长度、两字节校验与固定字段核对。设备 ID 不得只看明文头。保留 3,904 位中 3,892 位以外的 12 位的语义缺口。
- [#3](https://github.com/mmicko/prjtang/pull/3)及主线不能证明当期头部校验。[未合入的 #7](https://github.com/mmicko/prjtang/pull/7)针对同料号、TD 5.6.5 提出[双 CRC-32/MPEG-2 与存储块解释](https://github.com/mmicko/prjtang/blob/ea17efdd105075a686df0dd9c3144986e2c52929/docs/architecture/bitstream_format.rst#L68-L104)。这里将其作为待检验假说，单列两种计算范围，分别验证含、不含大端位长字。不试配多项式或未知映射。若与新工具不符，保留偏差并标明未确定的规则。按[主线写入器](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Bitstream.cpp#L842-L894)复查主帧之后的空块与结束位置；#7 指出直接照抄写入器可能丢失存储数据，尾块也不能直接代表 PLL 数量。
- 在原件的内存副本逐项试错。改同封装器件 ID，改 C7 帧宽，改 EC 数量，翻首帧和末帧各一个负载位，检查对应错误；命令级改动另用合法的命令校验，确保型号与几何检查不是只靠校验报错。独立改变位长、截断最后一块、移动帧边界、变更主帧尾部填充，均应定位到本层。若公开头部校验适用，两项分别损坏也应拒绝。恢复原输入重验。故障不写回文件，不能以读写往返或只查头部掩盖失效。
- 比较三个设计、四种预设和三个种子的主帧负载差异，只报告帧数和总位数。零差异不能证明时序或功能等价。仍需真实开关、单元配置位、时序与独立电路重建才能按[迁移和厂家比较条件](../../../docs/studies/fabric-benchmark.md)继续验收。

授权仅适用于本机隔离的 TD 对照。断网、无硬件，限读取上述 36 份自有镜像；不挂载 TD、器件库、授权或工程目录。禁用外部命令作为解码器。公开报告只发布汇总事实、方法与边界。

## 只读清点后补充的边界判据

在 `c5535453` 的登记后，隔离清点全部 36 份文件，见私有 `tdframes/initial/`。这一步只核对头字段存在性、命令种类、块长与数量，不判校验通过。每份有 1,280 个块；头部两项校验各为 32 字符。未见 ED 存储块。按主线的默认重写会多出 F5；本组实际为 C4 之后直接 F1，不能要求每份镜像都有 F5。以实际这组程序为范围，保留以下更严格的约束：

- 头部必须写对设计顶层、架构、完整料号；单独核对二进制 ID 与高低位顺序。两份灯使用同一顶层名，身份按归档目录而非头部推断。文件内每个字段长度须与已记录布局吻合。
- 结构与校验分别检查。主帧后是一块 15 字节零，随后依次为结束命令、两块 16 字节全一、四块 1,162 字节全零。原文档的 `78` 与 15 字节对应的是 0x78 位。零块也要核对，不能直接跳过；这里不为未使用的 RAM 或 PLL 模式作保证。
- 用 [CRC-16/UMTS（BUYPASS）](https://reveng.sourceforge.io/crc-catalogue/16.htm#crc.cat.crc-16-umts)和 [CRC-32/MPEG-2](https://reveng.sourceforge.io/crc-catalogue/17plus.htm#crc.cat.crc-32-mpeg-2) 的公开检验值核对实现。两项文件头校验只用 #7 的定义，不能替代局部 CRC。

## 在获准的 TD 对照主机上运行

从仓库根运行。需要 Linux x86-64、Python 3.10+、bubblewrap 与可用的非特权用户命名空间。只适用于这组 TD 复验的文件布局；`batch` 是私有 `20270101-066b90fb` 原件根目录。每项位于 `<题名>/<预设>-<种子>/td/design.bit`。每次用新的结果目录。

```sh
umask 077
mkdir -p .archives/through197/tdframes
python3 -B -m experiments.stage197.td.frames --samples "$batch" \
    --out .archives/through197/tdframes/first
```

[入口](frames.py)沿用 [TD 隔离选项](__main__.py)，只读挂载指定镜像、校验脚本与系统 Python 运行库。无宿主 HOME、授权、数据库、宿主设备和网络。三个设计各取 `default-1` 在内存中注错，依次验证全部故障并恢复。原件、逐项诊断和对照报告只在私有目录中留存。

- 在 `audit.json` 核对 `accepted`、`frames` 和 `failures`。每份失败保留最早一项；不能只统计成功样本。主帧按序号从零开始。成功时 `rejected` 中每个破坏点应出现三次。执行环境错误查 `diagnostics.log`。
- `deltas` 逐对记录仅换一个自变量时的帧数和逐位差异，不含传输头、校验与填充。若有任何失败，不输出差异比较。核对[适用边界](../../../docs/stage-197-td.md)后才可使用。

当前 36 份镜像的[实测范围与差异](../../../docs/stage-197-frames.md)按原始输入单列，不将 TD 镜像的校验通过计作原生实现。

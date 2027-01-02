# EG4 分频灯：让分段投影也经过完整的校验链

2027-01-02 UTC · 起点 `310d2fcd` · [七稿分别核过的 2,927 个位置](../joint.md) · [第 191 阶段传输声明](../../../../docs/stage-191.md) · [普通 TD 镜像的结构](../../../../docs/stage-197-frames.md)。这是已有放置、字段和独立读回基础上的协议试验，不是新盲题。只在获准的 TD 同机隔离环境比较。**不生成可下载的文件。**

## 先冻结可预测内容

[Project Tang 的器件记录](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L31-L44)和[主线写入器](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Bitstream.cpp#L842-L894)给出 F0 的 QFN88 器件 ID、C7 的 1,259 × 488 字节、C8 的 1,152 字节、F1 的复位校验、EC 主帧数和 F7 结束块。版本与用户码 C1 的四字节由本试验显式选择，不能依赖厂家默认值。普通命令 CRC-16/UMTS 独立起算，首帧续算 EC，其余每帧从零起算。按[头部协议提案 #7](https://github.com/mmicko/prjtang/blob/ea17efdd105075a686df0dd9c3144986e2c52929/docs/architecture/bitstream_format.rst#L68-L104)分别核对拼接块体和带长度传输的 CRC-32/MPEG-2，头内两个校验最低位先写。

- [旧格式示例](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/docs/architecture/bitstream_format.rst#L33-L65)用 BG256 的 ID，还列出 C5；不能直接用作 NG88 的 C4。主线写入器另带 F5，锁定的 TD 七稿没有 F5。[上游寄存器默认值标为 TODO](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/include/Chip.hpp#L66-L71)。先从已有 36 份原始对照与七组改稿清点 C2、C3、CA、C4 与 C1 的变化，按设计、选项、种子、内容差分列出；同一值不代表适用于其他工程。单独核对 C1 与头内 USER CODE 的正序与反序，不能把两个 CRC 的顺序直接套到用户码。
- 原生声明**移除**开头两块全一和同步标志（42 字节）、四项未证实设置及其校验（48 字节）。不复制任何厂家外围。自有文件头写明确的实验标识；C1 用 ASCII `XUMI` 的四字节，另换一个非对称值。不假设厂商自动生成这一数值。二进制区预期 1,273 块共 629,247 字节；外部长度为大端位数，共 2,546 字节。保留原 624,470 字节的 EC 和主帧区，不省略零帧。无 ED 内容；尾部四个空块只取这一组实测几何，不能推作所有器件或所有工程的硬核数。
- 同一 [Actions 构建 `d1bfd340`](https://github.com/DreamZora/xumi/actions/runs/53278589939) 直接读描述和源码；编制与生产都不挂载旧镜像。对七稿按[原联合条件](../joint.md)核对接线、单元、主帧和关键字段差分。校验从实发字节独立算出，不用原生布局作协议预期。相对首稿，主帧负载变化必须精确等于 TD 变化集合，计数为 0、2、49、51、51、2、0。逐帧局部校验的异或差分也须相同。若七稿 TD 的固定命令和尾部一致，校验覆盖长度在第一个变化字节后相同，则两类整文件校验各自相对首稿的异或差分也应相同；这不能用来证明绝对值相同。
- 错封装 ID、错主帧宽、漏首帧 EC 续算、移动边界、破坏尾块、截断、两项文件头校验互换或单项错误、用户码文本与命令不一致，都应在协议层定位。改 ID 和宽度须保留有效命令和头部校验。完整传输正确但取了另一稿的主帧必须在对照中拒绝；恢复后再次核实。用原生 `device inspect` 另查有效和破损镜像。保留[上游传输缺项与未消费声明](../../../../docs/studies/pir-regressions.md)的故障边界。

原始资料、校准数据、包、二进制与完整诊断保存在本机私有目录。只挂载所需输入；不启动 TD，不操作板卡，不从未解释的字段补写配置。

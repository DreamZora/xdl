# 同一份配置的三种顺序：物理地址、报文字与校验输入

基线 `2aeb7983`，2027-01-02 UTC。第 191、194 阶段的追加判据。[整列传输](bank-ranges.md)已能对每个物理帧独立放置纠错位。普通 CRC 只读发送字节，表达不了每发一个字还参与若干位地址、或同一列按位平面和按字节分别校验的情况。两种需求都落在已有 `bank`，不在求解器、设备名或命令分发里加分支。

## 按写入地址计算传输校验

- [X-Ray c9f02d85](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/xc7series/crc.h#L13-L42) 对每个写入值按 32 位低位在先、随后目的寄存器 5 位低位在先计算反射 CRC-32C（初值 0、无末异或）。命令头和空操作不参与校验。代码应允许其他位数的标签，不能识别寄存器名。用一份短报文和两种标签宽度验首差，标签越界、字长不齐、计数字段溢出、未知键必须失败。先发出的数据也要计入校验；不能用固定前置状态代替。
- 用原 [XC7A35T 三设计](../stage194/targets/xc7-combined-check.md)交错改参数、换接脚、撤回，在固定同一包上生成 10 个报文。同步字、复位校验、器件 ID、首地址、写配置命令、FDRI 载荷字数和校验逐项核对；不能只有帧数据。Type 2 长度为 `5,420 × 101 = 547,420` 字，含 12 个补帧。每次对照旧的独立 FDRI 回放与单独的 Project X-Ray bitread，独立复算每个报文的 CRC。截短、改设备 ID、错误个数、坏 ECC、重排数据重算 CRC 均必须能区分。保持前面和后面的固定字不变；仅改一条记录时另查缓存未陈旧。
- [上游 #2573](https://github.com/f4pga/prjxray/issues/2573) 与[读取器](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration.h#L276-L355)：不能以生成或反解成功代替料号、长度与地址次序。投影只作命令和载荷核对，不含 START、板卡初始化或完整控制，不能下载。

## 按同一列的位平面和发送字节分别校验

- [Mistral 665cb3c2](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L12-L37) 的普通配置列用两种扫描。先依次读小端 32 位字的第 31 位、30 位直到 0 位；每个位平面按字顺序。左移 CRC32 初值 1，多项式 `0xf4acfb13`。再按字节计算 CRC16/MODBUS，含前导、前一校验和两字节填充，结果都写小端。独立查非 220 字帧、未对齐来源、边界位与字节调换，换校验条件后缓存不得沿用旧结果。
- [SX120F 的普通列](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L155-L204)共有 7,605 列，逐列从 880 字节变成 916 字节，九个各 256 列的区间不写第一种校验而必须发零。检查首末标志、各边界、原始数据及两种校验，恢复原件。上游 [e48ce11b](https://github.com/Ravenslofty/mistral/commit/e48ce11bcd1007083f41db9cf1e5d0040cc15a65) 涉及压缩和尾段，本试验不使用压缩，不提供 ORAM、PRAM 或完整 RBF，未用位置的零不表示已知默认值。

两种语法旧包不声明时均保持原行为与序列化。复跑用 GitHub Actions 手动 `pir` 和 `physical-kits`。生产、校验与独立对照分开进行，脚本不参与 Xumi 交付。

[Actions 53242211922](https://github.com/DreamZora/xumi/actions/runs/53242211922/job/164879932139) 的 `944fff30` 通过通用 Rust 检查与[两组隔离字节对照](evidence/53242211922/frames.json)的 `words`。60 字节的逐记录检查和 52 字节的整段带标签检查分别拒绝 7、8 个损坏输入，恢复后读回正确；另有错键、错误区间和字数溢出拒绝。同期 Cyclone V 的物理坐标错误不属于这两组校验，按[原失败](../stage194/targets/cv-bank/evidence/53242211922/README.md)单列。

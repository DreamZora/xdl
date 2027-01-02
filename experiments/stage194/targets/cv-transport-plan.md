# 194 · SX120F 单列头、EDCRC 和整列 CRC16

基线 `a28ef822`，2027-01-02 UTC。保留[原 880 字节裸列](cv-bank-plan.md)的一份器件包、三种电路、相同的角色和地址，另交一份显式静态数据来描述 **7,605 × 916 字节的未压缩 CRAM 列段**。不补 ORAM、PRAM、尾部、封装或未知的器件默认值，不是 RBF，不可烧写。

## 两个校验覆盖不同内容

- 按 [SX120F 型号、帧参数与跳过区](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc#L32-L52)和 [Mistral 665cb3c2 写入顺序](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L143-L200)核对。列号从 0 计。首列的前 3 字节为 `84 3e 01`，末列为 `42 9f 00`。28 字节的列头其余部分皆零，其他列头全零。每列偏移 28…907 是原始数据字。
- [EDCRC](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L26-L39)只对 220 个小端数据字计算：先取每个字的最高位，再逐平面降到位 0。初值 1，左移多项式 `0xf4acfb13`，无末尾异或。字节 908…911 存小端结果。九段各 256 列必须是零值，仍保留字段。最后一个起点 7,605 是哨兵，不能再加一段。合计 2,304 列停算、5,301 列参与。
- 偏移 912、913 固定为零。偏移 914、915 的 [CRC16](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L14-L24)对列内前 914 字节复算，包括首尾标志、EDCRC 和间隔。初值 `ffff`，按每字节低位先入，右移多项式 `a001`，低字节先发。参考值对照 `123456789 → 4b37`。
- [上游格式修复](https://github.com/Ravenslofty/mistral/commit/e48ce11bcd1007083f41db9cf1e5d0040cc15a65)涉及压缩尾部和 ORAM，不将压缩区或整文件偏移代入裸列。按[输出和反例规则](../../../docs/studies/pir-regressions.md)及 [Mistral #17](https://github.com/Ravenslofty/mistral/issues/17)，不能以普通解包器能读一份文件推断整片语义，更不能假定每列都计算 EDCRC。

## 必须能拒绝什么

手动 Actions `validation=pir`，先生成相同修订的 `cv-bank`，再执行 `python3 -B -m experiments.stage194.targets.cv_transport target/release/xumi "$RUNNER_TEMP/hardware/cv-transport"`。每个交付目录只提供原始工程和同一编制包。检查程序从同一次运行的相邻目录读取旧配方原件，未交给生产端。

1. 编制一次，交替运行 `pair`、`split_match`、`crossing` 原稿、两次变化和撤回共 12 份。逐列核对物理地址、首尾、数据、两种校验和禁用边界。主载荷共 6,966,180 字节；每份去掉帧封装后须逐字节等于同题的 6,692,400 字节裸列。比较逻辑电路与布局；三个撤回的主载荷恢复。另核对 `KEY=9 → 25` 仅改变第 1,509、1,519 列及本列相关校验。
2. 原稿实际内容集中在少数列，另在测试副本对各停算段两侧和段内的边界列写入非零数据。分别核对 `start−1`、`start`、`end`、`end+1` 的 EDCRC 和 CRC16，不能由空白列补零冒充正确的边界。此副本不进入上述三项工程。
3. 独立读取和只挂器件包与镜像的 `device inspect` 均应拒绝：截短末列、首尾标志损坏、未更新校验的数据、错 EDCRC、禁用列错误启用、坏间隔、错 CRC16。部分错误重算正确 CRC16，不能被其掩盖。再改一处有效真值位并修好两种校验，原生格式读回应给出实际改变的位，独立对照则应在数据处拒绝。回退后原位和传输状态正确，读回首末配置位。不把普通列内校验视作整片正确性的证明。

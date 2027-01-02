# EG4 配置字：可以查出哪一位变了，不能据此写出该位

2027-01-02 · [预登记与复跑](../experiments/stage197/tdcarry/headers/README.md)（`f70e02b65`）· [原传输片段](stage-194-eg4-transport.md)

**C2、C3、CA、C4 仍不能纳入生产。** 在 EG4S20NG88 普通未压缩分频灯中，可以检查四条命令各 12 字节的布局，也可按已知对照定位载荷变化；本次没有找到从用户设置独立算出这 128 位的依据。原生片段仍缺这 48 字节及起始 42 字节。

## 哪些定义有出处

[Project Tang 的读端](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Bitstream.cpp#L475-L534)将 C2、C3 称为 CFG_1、CFG_2；CA、C4 仅以命令命名。本器件不是采用短 C4 的 CPLD。[写端](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Bitstream.cpp#L894-L902)和[另一个头部实现](https://github.com/mmicko/prjtang/blob/ea17efdd105075a686df0dd9c3144986e2c52929/libtang/src/Bitstream.cpp#L930-L938)都从对象取四个 32 位字。[公开命令样本](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/docs/architecture/bitstream_format.rst#L33-L65)的器件 ID 不同，且使用 C5。[TD 4.2 手册的生成选项](https://justanotherelectronicsblog.com/wp-content/uploads/2018/11/TD_User_Guide_V4.2_english.pdf#page=124)说明 time_info 控制时间显示，没有给出四字的位表。旧版选项不能替代当期实际属性报告。

以空行后首字节为 0，四个操作码分别位于 56、68、116、128。各块前有两字节位数，块内依次为操作码、零、两字节长度 6、四字节大端载荷、两字节 CRC。偏移只适用于[本组布局](stage-197-frames.md)。

## 关闭时间显示会触发旧文件长度检查

在 TD 2026.2_SP1 对同一用户 PNL 与 ADC 单独设置 time_info。三次重载的实际参数和去掉时间前言后的 PNL 均符合预期。与原稿相比：

| 设置 | 文本头字节（不含空行分隔符） | 二进制区差异字节 | 旧读取器 |
| --- | ---: | ---: | --- |
| on | 300 | 0 | 通过 |
| off | 275 | 0 | file.size |
| 恢复 on | 300 | 0 | 通过 |

旧入口要求该灯文件恰为 629,639 字节，关闭显示后只有 629,614 字节。保留此失败；另从实际分隔符读取并核对完整二进制区，三稿的块体和传输校验均正确。旧版号 0xA5 和下拉两份正控均检出 C1 改变，四字不变。

[独立错项检查](../experiments/stage197/tdcarry/headers/check_words.py)仅在内存改动单条命令。逐位翻转并重算局部校验后，128 项均通过命令结构和 CRC 检查，但与原灯对照时均能定位命令和位号（最低位为 0）。另拒绝四次坏校验、C2 与 C3 双向错置和 C5 冒充 C4，共 135 项；原命令恢复通过。这里检查的是相对变化，无法排除对照自身设置错误。

下一步需要适用于该料号和工具版本的公开寄存器位定义，包含保留位要求、合法取值和启用条件，或能独立改变对应字段的文档化用户选项及恢复对照。没有这些依据，不能把未变化的位置当作默认值。本次仅测用户文件，未操作硬件。

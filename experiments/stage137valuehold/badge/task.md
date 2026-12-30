# 撤销通行标记

只改 badge.xdl 同步块中的 slot 初值、解码及状态更新，不改输出、端口与其他代码。
仍只用一份 slot:Badge 状态。高电平同步复位或 cancel 为 1 都须清空标记；
否则 lock 为 1 时忽略所有填写请求；其余情况只在 claim 为 1 时更新。
写入字按最高到最低位依次为 valid、rank、offset，offset 为二位补码。
首拍复位；下一拍 claim=1、word_in=23，无锁无撤销，应见 raw=23、late=1；
再拉高 cancel 与 lock，即使 claim=1 也要见 raw=0。所有输出均在上升沿后观察。

三元选择写 sel ? a : b。位编号从低到高；bit_at(word_in, i) 取 bit，
slice(word_in, high, low) 取无符号字段，as_sint 保留位型按补码解读。
记录按名构造，字段都必须给出，pack 生成位串。

# 双声道提示音

只可以修改 cues.xdl 的同步块内部。保留单个 saved:Bank 状态和已有输出。
在非复位上升沿，erase 无条件同时清空两个 Cue（包括所有字段），即使冻结也清空。
否则 freeze 为 1 保持；其余情况下使用 word_in 更新被选中的通道，left 选 0 号、
right 选 1 号，可同时写入两个通道，未选中的保持。同步高复位覆盖一切，清空两个值。
word_in 高位到低位依次为 on、duration、gain，gain 为三位补码。公开例：复位后只给
right=1、word_in=77，其余控制为 0，下一沿后 backup 应为 77。再同时拉高 erase 与 freeze，沿后为 0。

三元选择写 sel ? a : b。array_of(Bank, a, b) 的两个元素对应下标 0、1。
位编号从低到高；bit_at(word_in, i) 取 bit，slice(word_in, high, low) 取无符号字段，
as_sint 保留位型按补码解读。记录按名构造，字段都必须给出，pack 生成位串。

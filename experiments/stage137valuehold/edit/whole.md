本臂使用整体值写法：用 unpack(Cue, word_in) 解码，用 Bank.zero 作寄存器初值和清零。
不再用 bit_at、slice 或 Bank(0)。

直接修改 Xumi。可照已有写法增加一个相同 RAM 副本。部分写用 write a(waddr,wdata,accepted,bits)，bits 是和 wdata 同宽的逐位使能。repeat(bit_at(v,1),6) 重复第二位六次，cat(hi,lo) 拼接，& 按位与，!(v == 0) 为非零。

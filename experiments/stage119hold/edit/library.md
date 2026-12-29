请导入 trial.memory，用该库的两路存储，不直接声明 RAM。代码格式：
import trial.memory
在 sync 内部例化：
inst table = memory.multi_read[R = 2, W = W, D = D, POLICY = 1](
    clk = clk, rst = rst, re = enables, raddr = addresses,
    we = paint, waddr = index, wdata = pixel, mask = mask)
其中 POLICY=1 读旧，2 读新。enables 为两位使能，addresses 为两地址拼接，table.q 为两字拼接，同一通道均在低位。cat(hi, lo) 拼接，slice(x, W - 1, 0) 截取低 W 位（闭区间）。同步高复位、停读保持、写入掩码行为如题所述。

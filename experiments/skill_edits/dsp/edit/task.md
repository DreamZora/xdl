# 把独立增益改成双声道交叉混音

当前 stereo 分别用系数 a、b 调整左、右声道。改为 a 控制本声道增益，b 控制另一声道混入量，两路同时使用本拍的同一对系数。

只改 stereo.xum 和 mix_lane.xum。顶层端口和两个模块的参数、默认值及合法范围不变：样本和输出是 W 位补码（W ≥ 2），系数是 G 位补码（G ≥ 1），小数位数 0 ≤ F < G。保留组合模块 mix_lane 的端口 x、gain、y，增加输入 cross_x: sint[W] 和 cross_gain: sint[G]。实例 l、r 分别产生左、右结果；x 接本声道、cross_x 接另一声道，gain 接 a、cross_gain 接 b，均直接连接。

按补码解出的整数计算。令 Q(s) 为先向下取整到 floor(s / 2^F)，再限幅到 [−2^(W−1), 2^(W−1)−1]。左输出 yl = Q(left × a + right × b)，右输出 yr = Q(right × a + left × b)。中间乘积和总和不得丢位、回绕或提前取整。仿真文件中负数用非负补码位型表示。

保留单级输出寄存器：上升沿前可见旧值；同步高复位 rst 优先清零全部输出。否则 advance=0 时全部保持；advance=1 时 valid 更新为 fresh，fresh=1 才把本拍结果同时写入 yl、yr，fresh=0 时两路数据保持。不得增加延迟或其他状态，寄存器共 2W+1 位，默认 17 位。

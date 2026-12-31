修改 dispatch.xum，让分配器本地校验远端建议。保持参数、端口、寄存器、驱动、同步高复位、装载及保持时序。W 是任意合法正宽度。rst=1 上升沿仍将所有输出清零，否则 take=1 上升沿同时更新：
- 每路 offers=1、busy=0 且 allowed=1 才可用。available 存可用路数。route 存可用路中最小的编号，从最低位 0 开始。无可用路时 route=0。
- distance 存这次有符号补码 skew 的精确无符号绝对值，即使无可用路也更新。
- confirmed 仅在有可用路、reported 等于本次可用路数且 claimed 等于本次最小编号时为 1。
take=0 且无复位时保持全部输出。不能新增状态或周期。W=5，offers=31、busy=1、allowed=23、skew=-16、reported=3、claimed=1 应得到 3、1、16、1。

# 转发器载荷改版

外部接口不变。新版 W+2 位传输字从高到低依次为 mark（1 位）、data（W 位）、tail（1 位）。两个发送端都使用新版，两个接收端仍分别给出正确的 data 与两个标志。每个上升沿 rst=1 时同步清零全部缓存，否则仅在本路 take=1 时采样本路有效载荷；当拍沿后可见，停顿保持。两路编码后的引脚也必须按新格式读出。旁路值仍为当拍输入两项的异或。

只能修改 frame.xum、unframe.xum。保留接口、参数、实例路径、所有既有寄存器及延迟，不得增加状态。W 为正整数。提示：cat(hi,lo) 拼接，slice(x,h,l) 取无符号字，bit_at(x,i) 取一位。旧编译入口是 xumi hub.xum --lib frame.xum --lib unframe.xum --lib bypass.xum --sim public.jsonl。

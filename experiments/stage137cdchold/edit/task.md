# 过磅通知改版

修改 `notify.xum`，只改指定副本。保留模块名、端口顺序、异步 FIFO 深度参数、双时钟沿、共同复位、单次握手和零额外流水。源端入队 `offer && ready`，目的端出队 `valid && take`。数据在等待中保持，空时四项数据输出全零。共同低有效复位丢弃全部在途通知。保留已有 `Notice` 名字。

通知从只传重量扩为四个字段。声明顺序必须是 `last: bit, lane: uint[3], load: uint[6], bad: bit`，其中 `load` 是重量位型。把四路输入按名字构造为一条记录；接收端四个引脚 `value, origin, fault, tail` 分别取回 `load, lane, bad, last`。外部输入从不承诺连续有效，也可能有同重量不同标志的通知。使用给定那一臂的通道方式；不得调换通道方向、用跨域组合线或其它新语法绕过。

- 旧写法：保留 `async_fifo[$packed_width(Notice), D]` 和显式 `pack`。记录声明中的第一项占最高位；低位从 0 算。接收用 `slice(link.data, HIGH, LOW)` 取无符号向量，用 `bit_at(link.data, N)` 取单比特。
- 新写法：保留 `async_fifo[Notice, D]`，直接发送 `Notice`，接收端先 `let received = link.data`，再按字段读取，禁止打包与手切字段。

只作源码修改。可在写好首稿后执行指定程序 `xumi notify.xum --emit signature`，仅按公开编译诊断修正，最多两次。保留首稿和修正前各稿及其完整诊断。约束 900 秒，勿读其它工程、测试或版本历史。

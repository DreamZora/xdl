Xumi 不加分号。同步块依次写 ram 声明、let 和 port 绑定、write、drive。let 推断类型；也可写 `let hi: uint[3] = select ? 7 : 0`。cat(hi, lo) 拼接，slice(x, h, l) 取闭区间，bit_at(x, i) 从低位按 0 编号。! 取反，& 按位与。

`port item = read_new(slots, addr, re)` 在使能沿后得到本次写入合并后的字，关读保持。read_old 则给出旧字。写法 `write slots(address, data, we, mask)`，mask 是与数据同位宽的 uint，1 表示写入。复位按题意生效。记录声明顺序从高位到低位。构造记录时必须指定每个字段的名称与值。

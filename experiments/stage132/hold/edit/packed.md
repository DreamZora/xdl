请使用原有无符号 RAM，保留名称 slots，按 Ticket 总位宽声明 `uint[W + 3]`。写数据用 `pack(packet)`；读出显式拆位，按要求重建 Ticket。

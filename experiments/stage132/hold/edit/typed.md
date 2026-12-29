请使用新增的具名 RAM，声明 `ram slots: Ticket depth D`。写数据直接引用 packet；读出是具名 Ticket，不需拆位或重建记录。写掩码仍用与 Ticket 总位宽相同的 uint。

# 语法速查

- sync rising(clk) reset high(rst) 块内依次声明全部 reg、所有 let/inst、每个寄存器唯一的 next、各输出唯一的 drive。没有分号。示例：`reg full_a: bit = 0`、`reg item_a: uint[A] = 0`、`let pop_a = full_a & take`、`next full_a = va | (full_a & !pop_a)`。next 同时读取沿前状态，同步复位优先。未读输入允许。
- `!` 非、`&` 与、`|` 或、`cond ? lhs : rhs` 选择、`cat(hi, lo)` 高低位拼接。bit 和 uint[1] 不等价；无效时可写字面量 0。避免变量名使用 next、step、left、right、high、low 等保留字风险。

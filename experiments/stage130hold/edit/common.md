Xumi 模块体中先写局部类型声明，再写组合信号 let，最后每个输出只能有一个 drive。语句无分号。可写 let chosen = active ? a : b；用 & 联合 bit 条件，例如 let go = valid & (n == 2)。用 cat(x, y)（只接收两个参数，可嵌套） 按高位到低位拼接；slice(word, hi, lo) 得到静态闭区间。


采用新写法。把 ACTIVE、TOTAL、W 放在方括号内三个公开参数之后，每项写成 `const 名 = 表达式`，用逗号分隔，能用于端口和正文。用 `$uint_bits(n)` 求表示无符号值 n 所需的最少位数，`$packed_width(类型名)` 求本地记录宽度。两处拍数转换共用一个放在 struct 之前的模块内编译期函数，示例语法 `const fn product(a: pos, b: pos) -> pos { return a * b }`，按位置传参，不能捕获外部变量，可在头部派生项中调用。请使用以上全部新写法。

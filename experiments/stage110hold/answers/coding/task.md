修改 packet.xdl，让标签比较寄存器支持反射格雷码（BRGC）链路，不改端口、参数、时钟、同步高复位、装载及保持时序。W 是任意合法正宽度。上升沿 rst=1 时三个输出清零，否则 load=1 时同时更新：
- send_code 保存 tag 的 W 位逐位反相值转换为 Gray 后的结果。
- read_tag 保存收到的 Gray 数 incoming 解码为无符号整数后的值。
- agrees 比较原始 tag 和这次解码得到的新值，相等为 1。
load=0 时所有输出保持。不能添加额外状态或周期。W=4, tag=5, incoming=7 时应得到 15、5、1。使用分配给你的写法，不修改其他源码。

可将组合表达式或例化放在 sync 前，供寄存器的 next 读取。语句不写分号。支持 let tmp = expr。按位异或 ^，逻辑非 ! 仅限 bit；uint[W] 全 1 可写 ((tag & 0) -% 1)，-% 为定宽回绕减法。任何新增模块级名称须避开关键字。

写法：在 module 前用 import trial.coding，必须将两次转换分别交给同一库的两个模块。编码示例 inst enc = coding.binary_to_gray[W = W](binary = x)，结果 enc.gray；解码示例 inst dec = coding.gray_to_binary[W = W](gray = y)，结果 dec.binary。两者均为无状态同宽的组合逻辑。

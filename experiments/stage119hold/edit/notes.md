Xumi 文件按给出的模板书写，无分号。import 位于 module 之前。同步块内先声明所有 reg、ram，再依引用次序写 let、port、inst，最后 write、next、drive。let 自动推断类型。bit_at(x, 0) 取最低位，! 为逻辑非，& 为按位与，c ? a : b 为选择。bits(D - 1) 为所需地址位宽，最小为 1。

# 可变采样延迟和差分参考轨

[第三、四轮登记](../../through165/README.md)。控制时序为上升沿、同步高复位。复位或清空高于采样使能，清除两路全部历史。主轨延时 N 个有效沿，N=0 直通，包括停采与清空期间；N>0 时当前沿后显示最近第 N 个有效样本。开启差分时，编码输出为该值与再早一份已接受样本按位异或；缺少的历史按零处理。对照[显式正整数编码](explicit/scope.xdl)与[候选写法](typed/scope.xdl)，保持主轨和单拍参考轨的身份，用第二份独立输入避免寄存器被合并。

[独立预期](oracle.py)直接索引历史输入，不逐级模拟。每轮用七档参数检查 W=1、5、65，N=0、1、2、3 与开关真、假；沿前与沿后分别打分，含停采一拍清空、复位和双路并发。核对每个展开寄存器的路径和宽度。错把布尔参数当整数、以 1 表示真、取零位宽、混用两路差分模式或撤回参数后沿用旧结构均须检出。实际语法以冻结程序为准。

[独立修改](TASK.md)在原工程上改变参考轨。每种起点一份新会话，三份源码、同一说明与两组公开激励，限 15 分钟，最多两次公开修正。每次保存完整稿、用时和首诊断。实际使用三个新增参数，零偏移、开关翻转与异宽逐项检验；未满足参数约定或新增隐性状态视为失败。两份参考解封存在 solution，不提供给作答者。

从仓库根预检显式版公开样例，x 指向 `4a0af7b5` 的程序：

```sh
d=experiments/stage158hold/params
"$x" "$d/solution/explicit/scope.xdl" --lib "$d/explicit/trail.xdl" --lib "$d/tap.xdl" --sim "$d/public0.jsonl"
"$x" "$d/solution/explicit/scope.xdl" --lib "$d/explicit/trail.xdl" --lib "$d/tap.xdl" -P LAG_CODE=4 -P REF_W=7 -P OFFSET_CODE=3 -P REF_TYPE=2 --sim "$d/public1.jsonl"
```

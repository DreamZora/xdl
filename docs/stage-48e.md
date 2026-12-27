# 48e　超宽位操作的普通 XDL 组件

[F33 定宽操作](language-feedback.md#f33-参数化移位与位串重复)解决了参数化拼接和移位表达。运行时字段合法性（F03）、符号填充及宽度（F07）仍有多种合理策略。本轮用[预登记](../experiments/stage48e/README.md)的三种组合接口验证。调用者可以在同一拍读出旧字段并生成新字，不引入寄存器、存储器、时钟或隐式使能。

## 接口合同

[std.words](../stdlib/std/words.xdl) 的模块使用 `uint[W]` 输入 `data_in`，距离或偏移为 `uint[K]`，默认 W=8、K=bits(W)。所有参数为正。位号从最低位零开始，边界以完整输入比较。

| 组件 | 运行规则 | 扩展和成本 |
| --- | --- | --- |
| [XWideShift](../stdlib/std/XWideShift.xdl) | 左移补零。右移由 arithmetic 决定补符号或补零。amount ≥ W 时完全填充 | 用一个 W+1 位算术右移供两种填充方式共用。K 可独立于 W 选择。没有旋转或自动掩码 |
| [XRotate](../stdlib/std/XRotate.xdl) | amount < W 时 valid=1，输出左右循环结果。其余情况 valid=0，left 与 right 均保留输入 | K ≥ bits(W−1)。反向移动拆成常量 1 和 W−1−amount，避免在最少位数的距离线上编码 W。代价包括反向距离计算与选路 |
| [XWindow](../stdlib/std/XWindow.xdl) | 1 ≤ N ≤ W，默认 N=1。offset ≤ W−N 时 valid=1，extracted 返回原字段，updated 用 replacement 替换整个字段。越界时 valid=0、字段读零、整字原样返回 | K ≥ bits(W−N)。比较起始位置的上界，避免 offset+N 溢出。替换前拼接 W−N+1 个零再截到 W，使 N=W 时没有空宽度。提取、掩码和写回都需要动态选路 |

[环形采样](../experiments/stage48e/CircularMeter.xdl)先按帧首对齐，读取经过抽头偏移的补码采样，算术右移后写回，再恢复帧方向。允许跨原字尾部，不允许字段超出对齐后的帧。首位或字段越界时整帧不动。字段读取只依赖旧数据和偏移，因此可以反向连接调幅结果到同一个字段实例的替换口。独立模型按物理位置逐位采样和回写。

[请求发放器](../experiments/stage48e/DispatchRing.xdl)只保存 W 个待发位。先对某一槽增删请求，再从 cursor 起按环形顺序开放 span 个槽位。未占用的槽同样占据范围。span ≥ W 时覆盖所有槽。非法 slot 仅忽略写入，非法 cursor 禁止发放。hold 冻结写入和发放。高有效同步复位清空全部槽。grant 是组合建议，只在复位无效的上升沿采纳沿前结果，复位沿不交付。沿后同样检查新 pending 及当前输入对新状态的组合结果。模型用集合独立维护待发、可选与实际清除的槽。

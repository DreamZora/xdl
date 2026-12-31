# 从 Verilog 和 SystemVerilog 找回 Xumi

**原型已实现。** 默认输出在模块头写文件、行、列，在同一模块的关键语句后只写行、列。两者都从 1 开始。源位置只进入注释，移动行不改变信号名。下面可以直接在仓库根复查。

```sh
python3 -m experiments.syntax examples/shift/next.xum -P W=1 --emit v
python3 -m experiments.syntax examples/shift/next.xum -P W=1 --emit sv
python3 -m experiments.syntax examples/shift/next.xum -P W=1 --emit sv --no-source-comments
```

[ShiftIn](../examples/shift/next.xum#L7) 的 Verilog-2001 输出节选。定宽中间线和消费它的赋值分别指向切片和条件表达式。

```verilog
module ShiftIn(  // xumi:examples/shift/next.xum:1:8
    // ...
    wire history$slice = ({history, serial_in} >> 0);  // xumi:7:33
    // ...
    history <= (enable ? history$slice : history);  // xumi:7:31
```

SystemVerilog 在同一表达式内完成位宽转换，赋值仍指向同一行。

```systemverilog
history <= (enable ? 1'({history, serial_in} >> 0) : history);  // xumi:7:31
```

## 命名约定

| 对象 | 实际名字示例 | 如何反查 |
| --- | --- | --- |
| 用户端口、信号、寄存器 | `clk`、`tick`、`history` | 保留 Xumi 名字。Verilog 保留字采用反斜杠转义，末尾空白是语法的一部分 |
| 特化与实例 | `Lane$W$8 narrow` | 定义名带参数名和值，实例名来自调用点。顶层保持原名 |
| 实例输出 | `narrow$data` | 对应 `narrow.data` |
| Verilog 定宽临时线 | `count$add`、`history$slice`、`y$add_wide` | 目标加操作。回绕加减、扩位加、切片、取位分别用 `add`、`sub`、`add_wide`、`slice`、`bit`。同一目标同一操作重复才加 `$2` 等局部序号 |
| 参数表达式和端口操作 | `cells$wdata$sub` | RAM 写数据的减法。实例输入、读写端口和通道载荷均保留接收端角色 |
| 自动生成的结构 | `xumi$dst$release`、`xumi$link$cdc$seen_w_meta`、`xumi$cells$ram$mask` | 按域或对象、用途和角色分组。Xumi 标识符不含 `$`，可区分生成的层次 |

端口和寄存器指向声明，复位赋值指向初始值，更新与输出指向对应右值的根节点。多行表达式的行号可能在运算符处。RAM、复位链和跨域通道按生成块标出来源，发送、接收与写入分别保留对应位置。没有为每个 `end` 或自动展开的每一行重复加注。库调用 `Design.rtl(source=路径)` 可传文件名，只有源码字符串时只显示行列。工程构建按定义选择各自源文件。绝对路径通常转换成相对于运行目录的路径，控制字符转义。交付时若需去除路径与位置，用 `--no-source-comments` 或 `rtl(comments=False)`。

## 防止调试信息改变硬件

- [Chisel 与 CIRCT](studies/chisel-rtl.md) 的案例说明，多实例可能来自同一行。应将模块定义、实例调用点、端口和接线结合阅读。[Pair](../examples/hierarchy/Pair.xum) 中的 `narrow` 和 `wide` 仍分别出现在第 7、8 行。可用 [`--emit ir`](modules.md) 核对特化和实例关系。
- [SpinalHDL 的用户反馈](studies/spinal-rtl.md)指出行号入名让移动代码影响波形分组。Xumi 不把行号、文件名或全局遍历序号写进临时名。修改同一表达式内部仍可能改变局部消歧序号。注释不会增加端口、寄存器或 `dont_touch`。
- [定位回归](../experiments/syntax/test_source_comments.py)核对插行、恢复、路径特殊字符、层次实例、RAM 和通道。另有[临时名与保留字测试](../experiments/syntax/test_verilog.py)和[移动文件的增量回归](../experiments/syntax/test_incremental.py)。修订 `315b2211df8f` 的两种 RTL 各通过 108 组配置、11,238 个样本，108 组同拍等价。关闭注释后 115 份 SystemVerilog 与早期基线逐字节相同。Verilog-2001 的临时名已改变。
- Rust 的 [`--emit map`](stage-rtl-map.md) 从写入位置生成独立的双 RTL 映射，核对开关注释时的实例路径、特化、位、调用和驱动。`--verify-map` 可拒绝过期映射。已在双实例基例上核对 Yosys 合并与删除，通用网表、原语引脚和物理对象反查待后续扩展。不能假设综合后注释或信号名仍在。

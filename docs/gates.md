# 第四阶段实验 · 直接生成含状态的通用门网表

本页记录 Python 原型。Rust 工具链的 `--emit rtlil`、`--emit gates` 和 `--emit netmap` 见 [8a 验收](stage-8a.md)。原生存储端口和跨域通道仍在迁移规划内。

[门级输出器](../experiments/syntax/gates.py)直接遍历已检查的 Xumi 硬件图，逐位构造组合门、触发器和锁存器。模块实例保留特化符号及各自的连接。生成时只用 Python 标准库，无需启动 Yosys，也无需写出再解析 Verilog。产物可用 Yosys 的 RTLIL 文本格式保存为 `.il`。

| 选项 | Xumi 输出的抽象层级 | 以存储器为例 |
| --- | --- | --- |
| `--emit rtlil` | [字级 RTLIL](../experiments/syntax/rtlil.py)，可保留宽位运算和存储端口 | 保留 `$mem_v2`，后续可选择存储器映射 |
| `--emit gates` | 单比特通用门和状态单元，另保留用户模块实例 | 写地址译码、带使能触发器和组合读选择树，全部由 Xumi 构造 |

两种输出都能用 `read_rtlil` 读取。文件扩展名相同，比较时应记录实际选项和读回单元类型。

## 从深度 3 的队列开始

在仓库根运行，命令会在当前目录写出 `fifo.gates.il`。

```sh
python3 -m experiments.syntax examples/storage/fifo.xum -P D=3 --emit gates -o fifo.gates.il
yosys -p 'read_rtlil fifo.gates.il; hierarchy -check -top Fifo; check -assert; stat'
python3 -m unittest experiments.syntax.test_gates
```

[队列](../examples/storage/fifo.xum)默认字宽 8。读回后可直接数到 24 个 `$_DFFE_PP_`，恰好三行。深度 3 的地址 3 在读选择树接零，没有为它分配第四行数据。头指针、尾指针与占用计数各 2 位，由 6 个 `$_SDFF_PP0_` 保存。同步复位只清这 6 位并禁止写入数组。

## 映射规则

- 内部位序从低到高，输出 RTLIL 拼接时从高到低。切片和拼接只重排连线。算术逐位传递进位，`+&` 保留最高进位，`+%` 舍弃进位，`-%` 反相第二个操作数并置初始进位为 1。等值比较把逐位异或结果树形归约，无符号大小比较让更高位的不同值覆盖低位判断。
- 只复用操作及输入相同的组合门。触发器、锁存器和实例各自保留。`xumi_at` 属性记录声明或生成点的行列，共享门指向首次构造处。复位常量逐位决定状态单元的置位或清零极性。双沿更新同一状态报 `E_TARGET`。
- 同址转发按有效写掩码选择新旧位，越界写入禁止转发。同步读输出有专用触发器，组合读不增加一拍。数组初值不指定。
- [跨域映射](../experiments/syntax/gates_channel.py)在两侧分别实现异步断言、两级同步释放与启动确认。`sync_level`、请求与确认、格雷指针同步链均带 `ASYNC_REG`。事件与队列采用[第三阶段握手规则](storage.md#两个时钟如何交付)。

## 读回实测与边界

在实现提交 `e3ed5c6e7281` 对应的代码上，用 Yosys 0.52 执行 `read_rtlil`、`hierarchy -check`、`check -assert`，在进一步综合或映射前统计。总数包含 DFF。保留的数据通路、重复寄存器或恒定状态仍可能被下游优化。

| 电路 | 参数 | 通用单元总数 | 其中 DFF |
| --- | --- | ---: | ---: |
| Adder | 8 位 | 49 | 0 |
| Blink | 默认半周期 25,000,000 | 143 | 26 |
| LevelBridge | 两个时钟 | 5 | 5 |
| Ram | 8 位，深度 5，`read_old` | 174 | 48 |
| Fifo | 8 位，深度 3 | 116 | 30 |
| EventBridge | 单槽 | 27 | 14 |
| AsyncFifo | 8 位，深度 4 | 153 | 64 |

行为对照先用 `write_verilog -noattr` 把已构造的门网表交给 Icarus 12.0，再运行原有独立激励。三种语法在[共同清单](../experiments/syntax/suite.py)上的 108 组、11,238 个样本通过。另将 `next` 的 36 组逐一与 SystemVerilog 输出在 Yosys 中用 `equiv_make`、`equiv_simple` 和 `equiv_status -assert` 对照，全部通过。该检查依赖匹配的同拍状态点。后续[直出专项](compiler-evaluation.md#rtlil-评估)扩至三种语法共 108 组，并加入技术映射后的组合与时序证明。时钟、层次、RAM 与跨域队列另外重放专用测试台。

门数与 DFF 数用于检查结构。当前未映射指定工艺库，也未验证物理时序、跨域偏斜或亚稳态。按位展开的数组随总位数增长，无法保留原始 RAM 宏。长进位链的时延尚未优化。二态等价和有限的四态样本不能覆盖任意 X/Z 输入下的算术传播。

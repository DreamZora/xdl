# 47a　按参数生成普通 Xumi

多路同构连接、坐标相邻关系、边界和内部电路的不同写法都能在编译前确定。
[12e 的 Python 模板](stage-12e.md)可以表达这些规律。现在也可以把普通 Xumi
放在 `.xum.in` 中，用一条命令按参数展开，不需要为每个工程另写生成程序。
本阶段交付[独立工程工具](../xumi_tools/expand/__init__.py)，不改变 Xumi 文法、
IR、库导入或编译器。输入信号控制的选择仍需写成实际电路。

## 使用

从仓库根执行，Python 3.10+ 标准库即可生成。下面用已有 Rust 编译器先检查再发布。
去掉 `--compiler` 和库参数也能单独生成，这种方式不会检查 Xumi 语法和电路。

```bash
compiler=target/p43/default/release/xumi
python3 -m xumi_tools.expand experiments/stage47a/Morph.xum.in \
    -P ROWS=3 -P COLS=4 -P DILATE=1 -o target/p47a/example/Morph.xum --compiler "$compiler"
python3 -m xumi_tools.topology target/p47a/example/Morph.xum 12
python3 -m xumi_tools.expand experiments/stage47a/Deskew.xum.in \
    -o target/p47a/example/Deskew.xum --compiler "$compiler" --library std.queues=experiments/stdlib/std/queues.xum
"$compiler" target/p47a/example/Deskew.xum --library std.queues=experiments/stdlib/std/queues.xum --emit sv
```

重用生成物前，在同一条展开命令末尾加 `--check`。工具在内存中重新展开，
比对输出与同名 `.xum.json` 的全部内容，无写入。原 `topology` 反查入口验证模板
和生成源码摘要，按需查询单行。要校验坐标本身和当前参数，请使用 `--check`。

### 模板约定

这段完整模板生成按级连接的反相链。第一级引用输入，其余各级引用左邻一级。
使用[独立的反相器文件](../experiments/stage47a/Invert.xum)时，将
`--lib experiments/stage47a/Invert.xum` 传给带 `--compiler` 的命令。
可直接运行的[完整故障版](../experiments/stage47a/Ring.xum.in)另有闭环开关。

```text
#param N = 3
module Chain(in data: bit, out result: bit) {
#for i in N
#if i == 0
    inst stage_0 = Invert(x = data)
#else
    inst stage_${i} = Invert(x = stage_${i[-1]}.q)
#end
#end
    drive result = stage_${N-1}.q
}
```

- 每条指令独占一行。先以 `#param NAME = 3` 声明十进制默认值，命令行
  `-P NAME=5` 覆盖。参数与循环轴为区分大小写的 ASCII 名字，至多 63 字符，
  避开 Python 关键字。拒绝重名、重复覆盖和未声明的参数。
  模板参数在生成时消失。普通 Xumi 模块参数仍由后续编译时的 `-P` 或实例绑定决定。
- `#for i in N` 遍历整数 0 到 N−1，内层维度可依赖外层值。
  `#if i + 1 < N` 支持单个 `== != < <= > >=` 比较，可选 `#else`，用 `#end` 收束。
  所有分支都检查模板表达式和名称，只有选中的分支求值并生成 Xumi。
  未生成分支的电路须在其他配置中另行编译。
- `${i}` 插入十进制整数。`${i[-1]}`、`${i[+1]}` 检查偏移后仍在该轴范围内，
  适用于相邻实例和跨行接线。先用条件选出合法边界。普通 `${i+1}` 仅计算整数，
  没有轴上界含义。`${r*COLS+c}` 等表达式允许括号及整数加减乘，
  每个中间值都须在 0 至 2³¹−1。禁止调用和属性访问。硬件信号不能决定展开。
- `//` 后的注释保持原样。模板为 UTF-8，支持 LF 和 CRLF，输出为 LF。
  使用 Python 的表达式解析器取得语法树后逐节点检查和解释，未执行 Python 源码。
- 上限为输入 1 MiB、16,384 行、每行 4,096 字符、64 个参数、8 个轴、
  16 层块、单轴 1 至 4,096 项。静态表达式至多 256 字符、深度 32。
  有效语句与循环迭代合计最多 65,536 次，输出 Xumi 最多 4 MiB。
  超限即拒绝。编译器仍有独立的展开、资源和位宽限制。

模板须位于 `--root` 下，默认为当前目录。生成文件与模板可以放在不同目录。
相对路径导入按生成后的 Xumi 文件位置解析。逻辑导入显式传递 `--library KEY=PATH`。
每行来源包含相对于根的模板文件、一基行号、轴名和零基坐标，兼容
[既有反查](../xumi_tools/topology/source.py)。编译检查使用同目录临时文件，
失败会保留原始 Rust 诊断，同时列出其中涉及的生成行及其来源。
`--compiler` 应指定受信任的本地工具。

已有目的文件只允许替换同模板生成且源码摘要仍匹配的一对文件。拒绝符号链接、
手改源码、缺少一半的结果或其他模板。模板错误和编译失败均发生在替换之前。
两个文件分别替换，未提供并发写及崩溃时的双文件事务保证。中断后请核验整对文件。

## 工程对照

[预登记](../experiments/stage47a/README.md) `2daaae6`，工程边界修订 `8036a480`。
`c948b54` 提供工具，`dc95602` 提交两类工程与独立模型，`4b82796` 追溯组合环，
`7ead1b1` 核对四种输出，`daffb2e` 归档[结果](../experiments/stage47a/results.json)。

- [图像模板](../experiments/stage47a/Morph.xum.in)读取一个二值帧。
  左上角是最低位，每行从左到右。取当前点、左、上、左上的 2×2 邻域，
  用边缘复制补齐，按参数选择腐蚀或膨胀。每次 `take` 沿后替换整帧，否则保持。
  [手写版](../experiments/stage47a/Morph.xum)直接写出六个布尔式。
  独立模型用坐标集合求交和包含，穷举各档全部 4,162 个帧值。
- [延迟线模板](../experiments/stage47a/Deskew.xum.in)通过
  [std.queues](../experiments/stdlib/std/queues.xum) 每路实例化一个 XDelay。
  延迟为固定值或基础值加通道号。每路独立使能，输入与输出均按低位优先分路。
  [手写版](../experiments/stage47a/Deskew.xum)分别接两路。
  独立模型按每路有效推进维护令牌队列，暂停时不重复交付。
  三档共接收 570 项，交付 550 项，复位清除 20 项，结尾已排空。

| 配置 | 轨迹拍数 | 顶层生成行 | 定义 / 含顶层实例 | HX LUT4 / FF |
| --- | ---: | ---: | --- | --- |
| 2×3 腐蚀，含手写对照 | 76 | 34 | 1 / 1 | 6 / 6 |
| 3×4 膨胀 | 4,684 | 58 | 1 / 1 | 12 / 12 |
| 1×1 腐蚀 | 5 | 14 | 1 / 1 | 1 / 1 |
| 2 路 5 位，延迟 2、3，含手写对照 | 384 | 22 | 3 / 3 | 12 / 30 |
| 3 路 7 位，统一延迟 3 | 384 | 28 | 2 / 4 | 24 / 72 |
| 1 路 1 位，延迟 1 | 384 | 16 | 2 / 2 | 2 / 2 |

共六组不同输入 5,917 拍。两份手写程序复用各自首组输入，不重复计入。
默认解释器与显式 ORC 使用同一[独立预期](../experiments/stage47a/oracle.py)，
首次复位检查沿后，之后逐拍查沿前和沿后。八份程序分别核对 SV、Verilog-2001、
字级及门级 RTLIL 的文件和映射。共 32 份产物均在映射前和映射后回放通过。
两级 RTLIL 先由 Yosys 转为 Verilog 供 Icarus 回放。映射采用
`synth_ice40 -device hx` 与原语数字模型。表中每行四格式的资源一致。
两项同尺寸手写对照均无额外状态、资源或延迟。三路同深度只需一个共享叶定义，
按三个实例分别计状态。未测布线时序、实物、未知态、模板编辑速度和更大规模。

### 反例

| 故障 | 观察 |
| --- | --- |
| 无效邻居、信号控制展开、零维度、未声明参数、嵌套超限 | [工具测试](../experiments/stage47a/test_expand.py)在发布前拒绝，旧的有效输出保持可复核 |
| 首级回接末级形成环 | Rust 报 `E_COMB_LOOP`，定位模板第 12 行的坐标 2、1 及第 9 行坐标 0，旧开链重新核对通过 |
| 图像左邻误接当前像素 | 首处错误源自模板第 17 行坐标 (0,1)。第 5 拍沿后帧期望 0 实得 2，输出驱动在第 39 行 |
| 延迟线高路误接低路数据 | 错接在模板第 19 行通道 1。第 4 拍沿后期望 2531 实得 2275，输出驱动在第 28 行 |

同宽接错仍能通过类型检查。故障位置来自已知注入与映射，仿真直接发现的是输出差异。
本工具适合能提前固定的重复结构。现有 Python 模板可继续处理任意布局，
本轮没有为运行时索引、跨域或握手发明新语义。

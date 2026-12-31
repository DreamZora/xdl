# 47c　枚举译码、漏分支与非法编码

**工程工具可以先把声明遗漏和非法输入分开处理。** [生成器](../xumi_tools/enums/__init__.py)在生成前拒绝漏分支、重复覆盖和重码。生成的普通 Xumi 模块在运行期同时输出动作和非法标志。两个调用者分别把错误锁存或只报一拍。默认逐分支译码保留可读性，显式 `--compact` 在本轮两例均把组合单元数降到手写水平，第二例门级仍多一级。

这覆盖 [45c 第四项](stage-45c.md#有限验收范围)中的有限编码选择。适用已知二态输入和常量结果。没有修改 Rust、标准库或 Xumi 语法。模块边界仍为 `uint` 与 `bit`，独立枚举间的同宽错接仍需另查。没有引入通用模式匹配、隐式类型转换、运行期异常或自动状态恢复。

## 使用方法

从仓库根运行，Python 3.10+ 即可生成。生成器只写标准输出，`--check` 重新生成并逐字节核对已有文件。先在独立目录通过检查，再把文件交给编译器。

```sh
set -eu
mkdir -p target
w=$(mktemp -d "$PWD/target/enum.XXXXXXXX")
src=experiments/stage47c
python3 -m xumi_tools.enums "$src/AudioMode.json" > "$w/AudioMode.xum"
python3 -m xumi_tools.enums "$src/AudioMode.json" --map > "$w/origins.json"
python3 -m xumi_tools.enums "$src/AudioMode.json" --check "$w/AudioMode.xum" "$w/origins.json"
target/p43/default/release/xumi "$src/AudioGate.xum" --lib "$w/AudioMode.xum" --emit sv
```

选紧凑版时在三次生成器调用中都加 `--compact`。例如[队列事件声明](../experiments/stage47c/QueueOp.json)将两个不同名字放在同一个分支，另为所有未命名的物理编码借用保持动作。

```json
{
  "version": 1,
  "module": "QueueOp",
  "width": 3,
  "result_width": 2,
  "members": {"Push": 1, "Pop": 2, "Peek": 4, "Hold": 6, "Flush": 7},
  "arms": [
    {"when": ["Peek", "Hold"], "value": 0},
    {"when": ["Push"], "value": 1},
    {"when": ["Pop"], "value": 2},
    {"when": ["Flush"], "value": 3}
  ],
  "invalid": {"as": "Hold"}
}
```

| 项目 | 检查与电路语义 |
| --- | --- |
| 声明 | UTF-8 JSON，不超过 65,536 字节，版本为整数 1。模块和成员以大写 ASCII 字母起始，只含英文字母、数字、下划线，最长 48 个字符。拒绝重复键、额外字段和缺项，不嵌入源码 |
| `members` | 1～64 个成员，`width` 与 `result_width` 各 1～64 位，编码和值分别是宽度内的无符号整数。拒绝布尔数、负数、浮点数和两个名字共用编码。支持跳号 |
| `arms` | `when` 列表非空，每个名字必须声明且恰好出现一次。同一分支内重复和跨分支重复均为 `E_OVERLAP`。漏分支为 `E_MISSING`。两组动作可以相等 |
| `invalid` | 必填。用 `{"value": 0}` 直接给常量，或用 `{"as": "Hold"}` 取该成员所属分支当前的值。二者互斥。不能用非法回退掩盖漏写的合法成员。即使完整覆盖物理编码也要求显式策略，日后扩大位宽仍有定义 |
| 硬件 | `code` 为 `uint[width]`，`value` 为 `uint[result_width]`，`invalid` 为 `bit`。对未列举编码输出回退值且 `invalid=1`。纯组合，无时钟、复位、状态、握手和额外拍数。使用者负责组合路径和非法输入的副作用 |

## 追溯与反例

[映射](../experiments/stage47c/results.json)用声明和 Xumi 原文 SHA-256 关联。生成的 `lines` 从第 1 行开始，值是 JSON Pointer 列表。沿着 `xumi --emit netmap` 返回的实例、源文件摘要和行号，可继续定位到具体成员、分支或回退策略。默认输出中 `/members/Pop` 在 QueueOp 第 3 行，绑定了 SV、V 的第 7 行和两级 RTLIL 的第 12 行。这些行号来自复测时两个输入文件都在同一临时目录的输出，换路径应重查映射。

- [单测](../experiments/stage47c/test_enum.py)检验错误类别和指针。把合法分支 `Pass` 重复到第四项时，错误定位在 `/arms/3/when/0`，并说明前一个归属。原始 JSON 的重复键在构造对象阶段拒绝，只能定位到根和键名。
- 只改 JSON 尾部空白，生成电路内容相同，旧映射仍报 `E_STALE_MAP`。篡改 Xumi 比较值报 `E_STALE_SOURCE`。紧凑输出保留被折叠成员的声明路径，映射到共用表达式或回退常量，不伪造独立信号。
- 把音频反相动作改成透传，声明仍合法。第 2 拍沿后 `sample_out` 应为 255，实为 1。把队列非法策略改成清零，第 3 拍沿后 `slots` 应为 1，实为 0。两种生成方式在解释器和四种输出综合前后均命中对应首差。类型和穷尽性检查无法自行判断动作意图。

## 两种工程与成本

[音频控制](../experiments/stage47c/AudioGate.xum)覆盖使能和禁止、四个编码与全部 256 个样本，另加 7 拍定向序列，共 2,055 拍。反相按 8 位补码回绕。非法输入静音且锁存错误至同步复位。[队列占用统计](../experiments/stage47c/QueueMeter.xum)覆盖 0～5 的每种起始占用量、8 个编码和两种使能，共 437 拍。非法事件保持计数且报告当拍错误。两例均由[独立参考](../experiments/stage47c/oracles.py)计算沿后和首次复位以外的沿前值。

手写版和两个生成版均逐码单验译码器，再对照调用者。额外检查位宽 1、6、64，包含 64 个合法成员和 64 位最大编码。六张三位试验表在两种模式下穷举，对照稀疏、稠密、满覆盖、恒定值和直通。边界表只跑解释器。

下面每格为 **组合单元数 / 最长组合级数**。每种输出都由 Yosys 0.52 用 `synth -flatten -noabc` 处理后按单比特原语统计。使用 Icarus 12.0 重放，RTLIL 在重放前由 Yosys 转为 Verilog。状态位数始终为音频 9 位、占用统计 4 位。没有测器件面积、布线或物理延迟。

| 调用者与输出 | 手写译码 | 默认生成 | 紧凑生成 |
| --- | ---: | ---: | ---: |
| 音频，SV、V、字级 RTLIL 各自 | 51 / 8 | 59 / 9 | 51 / 8 |
| 音频，门级 RTLIL | 50 / 11 | 58 / 11 | 50 / 11 |
| 占用统计，SV、V、字级 RTLIL 各自 | 56 / 16 | 62 / 17 | 56 / 16 |
| 占用统计，门级 RTLIL | 56 / 12 | 62 / 14 | 56 / 13 |

紧凑版只在缺口少于已声明成员时枚举未用码，此时整个编码空间少于 128 项。所有动作与等宽输入相同时可直通合法编码。其他情况可省掉结果等于回退值的选择。由此可能改变含 X/Z 的行为，不能据此替换未知输入验证。任意表都更快或更小的判断缺少证据，保留手写实现和默认逐分支实现。

## 复测

[预登记](../experiments/stage47c/README.md) `38cca22`，生成器 `bd2d5da`，调用者与参考 `37cc022`，首次结果 `24595e7`，紧凑版与完整档案 `f548d91`。固定默认 Rust 构建 SHA-256 前缀 `bee3e368`。这两题已经公开，后续只计回归。

```sh
python3 -m unittest discover -s experiments/stage47c -t .
python3 -m experiments.stage47c --quick
python3 -m experiments.stage47c --compare
```

快速入口仍检查实际四种导出和映射，跳过外部工具。完整复测需要 Yosys、Icarus、vvp 并比较归档中的程序摘要与工具版本。换编译器用 `--compiler 路径`，去掉 `--compare` 可把新结果另存，避免覆盖历史条件。

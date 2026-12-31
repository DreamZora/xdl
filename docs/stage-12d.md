# 12d　显式接线与字段布局

[F01、F02、F08](language-feedback.md) 的两个例子都能通过编译。视频的横纵坐标都是
3 位，互换后帧位置出错。MCU 局部地址从保留低四位改成低三位，信号引用完全不变，
偏移 8 却会回到 0。前者需要独立的端点意图，后者必须核对掩码常量。

交付[可选 Python 工具](../xumi_tools/wiring/__main__.py)，适用于普通 Xumi。工程自己指定
角色、字段布局和更新条件。工具检查现有电路，也能生成无状态的拼接、拆分和掩码。
不改 Xumi 核心、寄存器语义和已有工程。两个项目均为公开回归。

## 直接使用

从仓库根运行，Python 3.10+ 标准库和默认 Rust release 即可。

```sh
cargo build --release --locked
mkdir -p target/stage12d
python3 -m xumi_tools.wiring check experiments/stage12d/video.json \
  examples/video/VideoEdge.xum --lib examples/window/Window.xum \
  --lib examples/elastic/next.xum --compiler target/release/xumi
python3 -m xumi_tools.wiring layout experiments/stage12d/video.json Pixel \
  > target/stage12d/Layout_Pixel.xum
target/release/xumi target/stage12d/Layout_Pixel.xum --emit sv
```

`check` 对当前源码运行 `--emit ir` 和 `--emit map`，接受重复的 `--lib`、`-P NAME=VALUE`
和 `--image NAME=FILE`。核对两次编译前后 Xumi 文件的 SHA-256 与映射清单。成功时
stdout 给出 JSON，含选定实例、字段区间和十六进制掩码、端口声明、调用点、
驱动表达式与引用来源。失败时非零退出，stderr 给出 `E_WIRING` 和首个不符。
Xumi 编译失败保留原诊断。工具重新生成映射，未校验用户另存的 RTL 或镜像版本。

`layout` 从合同的 `layouts` 取单个名字，stdout 直接给出 Xumi。生成的
`Layout_Pixel` 可以通过 `--lib` 引入。[实际替换](../experiments/stage12d/__main__.py)
把 `value_strength`、`value_x`、`value_y`、`value_last` 分别接到计算值与窗口标记，
用 `packed_word` 送寄存级。另把寄存级的输出接到 `raw_word`，用 `read_x` 等四个口
拆开旧值。每个 `mask_字段名` 返回整字宽度的常量，例如 `mask_x` 为 `0x0700`。
读写两侧互不依赖，没有额外握手、时钟或寄存器。写使能、清除与同拍置位仍写在调用方。

## 怎样写独立合同

[视频合同](../experiments/stage12d/video.json)与[MCU 合同](../experiments/stage12d/mcu.json)
分别按行列约定、固件地址及端口分工手写。不能把编译结果直接抄成期望再检查自身。
以下片段可以单独保存成 JSON，用上面的 `check` 命令代替原合同，限定只核查两条连接。

```json
{
  "top": "VideoEdge",
  "instances": {"VideoEdge.stage": "Elastic$W$15"},
  "layouts": {
    "Pixel": {
      "width": 15,
      "fields": [["strength", 0, 8], ["x", 8, 3], ["y", 11, 3], ["last", 14, 1]]
    }
  },
  "checks": {
    "VideoEdge.stage.valid_in": ["input", 1, "window.valid_out"],
    "VideoEdge.x": ["drive", 3, ["field", "Pixel.x", "stage.data_out"]]
  }
}
```

- `top` 与 `instances` 指定顶层、完整实例路径和预期特化名。需要覆盖某实例的全部端口时，
  把路径放入 `complete` 列表。包括时钟和复位在内的任何漏项都会报错。其余位置只核对列出的检查。
- `checks` 每项按完整目标路径指定角色、正整数位宽和可选表达式。子实例 `input` 必须
  写父级实参，顶层 `input` 只声明宽度。`output` 核对输出方向、位宽及子实例输出线。
  还需核对该输出的驱动时用 `drive`。`bind` 核对 `let`，`next` 核对寄存器下一值。
  后三种表达式在目标所在模块内解释。IR 和映射交叉核对引用顺序、源区间与端口。
- 表达式中字符串是当前作用域内的直接引用，整数是常量，数组按 IR 的运算符和参数顺序书写。
  `["mux", 条件, 真值, 假值]` 保留分支顺序。`["slice", 高位, 低位, 信号]` 和
  `["bit_at", 下标, 信号]` 使用从 0 起的绝对位号。`["field", "Pixel.x", 信号]`
  按声明展开并查整字宽度。`["mask", "Address.offset"]` 要求实际常量为该字段的整字掩码。
- `layouts` 也可单独用于生成。每项由字宽和按低位到高位排列的 `[名字, 起始位, 位宽]`
  组成。宽度 1 至 4,096 位，名字为 ASCII 字母或下划线开头的标识符，后续可含数字。
  一位使用 `bit`，多位使用 `uint`。保留位需显式命名。拒绝重名、重叠、空洞、越界和倒序。
  生成的 Xumi 注释与 JSON 报告均保留指向原声明的 JSON 指针，例如
  `experiments/stage12d/video.json#/layouts/Pixel/fields/1`。

## 复测结果与边界

[预登记](../experiments/stage12d/PLAN.md)为 `d8725e7`，工具为 `c16aa3c`。
`c8213dc` 增补替换与综合检查，`0c72933` 提交回放，`4697acf` 加入过期位置检查。
[结果](../experiments/stage12d/results.json)记录基线 `f3d6050` 的实际编译器、
合同和工程源码摘要、诊断及行为首差。运行环境为 Python 3.14.4 和 Yosys 0.52。

| 工程 | 核对范围 | 注错结果 |
| --- | --- | --- |
| [VideoEdge](../examples/video/VideoEdge.xum) | 32 项，窗口与寄存级全端口，核对 3×3 窗口参与梯度的八个字节、坐标及帧尾 | 漏接和错向触发两个编译器 `E_PORT`。编译成功后，接错反压、互换坐标、解包取错位置和取到中心字节四项均由工具检出 |
| [R4c full](stage-r4c.md) | 27 项，看门狗全端口，桥和 GPIO 仅检查所列信号及驱动 | 工具检出片选替换、两路一位输出互换、字节选通错误、地址掩码错误和清除优先级颠倒五项 |

**行为判据独立保留。** MCU 用[已审查机器码](../experiments/mcu/firmware.py)执行
1,140 拍，未重新链接固件。把地址掩码 15 改成 7 后，访问 `0x1008` 时第 122 拍沿后
`pslverr` 由预期 0 变为 1。独立[看门狗](../experiments/mcu/watchdog.py)执行 597 拍，
把 `expire | (cause & !clear)` 改成 `(expire | cause) & !clear` 后，
第 36 拍沿后 `wd_cause` 由预期 1 变为 0。两处都保留了相同的引用次序。

**保留一项漏检。** 视频把 `dx +% dy` 改成 `dx +% dx`，输出接线合同仍然通过。
[逐帧参考](../experiments/video/oracle.py)在第 19 拍沿后查到强度应为 16、实际为 4。
检查只比较登记的驱动树，遇到引用即停止，不展开未登记的中间逻辑。等价的表达式改写
也可能要求同步修改合同。未做全电路等价证明、协议验证、复位优先级推断或时序评估。

**迁移与硬件分开统计。** 视频在临时目录中换用生成模块后，508 拍共 1,016 个事件
与原工程的完整解释器输出一致，两者分别核对原参考。Pixel、Patch、Address、Data 四份布局
共 159 组独立向量，包含每个单热点和全零、全一。每份生成模块的 SV、Verilog-2001、字级与
门级 RTLIL 均经 Yosys 综合，共 16 份。逐位回查输入与输出和掩码常量，均只有接线，无逻辑单元。
本轮没有重跑两台整机的四路综合、ORC、器件部署或人工编辑。原回归另查 MCU 48 项和视频
六个原故障。

```sh
python3 -m unittest discover -s experiments/stage12d -t .
python3 -m experiments.stage12d --compiler target/release/xumi
python3 -m experiments.stage12d --compiler target/release/xumi --hardware > target/stage12d/replay.json
python3 -m experiments.video --quick --compiler target/release/xumi
python3 -m unittest discover -s experiments/mcu -t .
```

11 项工具测试通过。未构建 release 时需用 `Xumi` 指定编译器，否则其中 8 项会跳过。
仅 `--hardware` 路径另需 Yosys。复测归档时分开核对二进制和工具版本，不同构建的摘要可能变化。

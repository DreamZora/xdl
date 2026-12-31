# 第 134 阶段：从不等价的输出回到出错的边沿

[单槽缓冲](../examples/elastic/next.xum)已经存了一笔数据。下游还没接收时，上游继续给出有效数据，
旧内容应当保持。[故障版](../experiments/stage134equiv/overwrite/Elastic.xum)只少了写使能中的
`ready &`，端口、状态位宽、握手和复位均未改变。下面把两版的门网表交给 Yosys，
再用同一条反例核对修复。

```sh
xumi=target/release/xumi
yosys="$(command -v yosys)"
old=examples/elastic/next.xum
new=experiments/stage134equiv/overwrite/Elastic.xum
"$xumi" verify "$old" --equiv "$new" --target gates --yosys "$yosys" >target/stall.json
"$xumi" verify replay "$new" --report target/stall.json
"$xumi" verify replay "$old" --report target/stall.json
```

第一条检查退出 1，报告 `counterexample`。一次实测在第 2 拍写入 64，第 3 拍阻塞却改写成 47，
第 4 拍沿前首次观察到两者不同。反例不唯一。第二条重放退出 1，`reproduced: true`；
第三条在修复版退出 0，`sampled` 仅覆盖这四拍。要核对同次写入的沿后值，
[计分表](../experiments/stage134equiv/trials/elastic.json)另用 5、7 重现第 3 拍沿后首差，
第 4 拍即使再次复位，沿前保持断言仍然失败。

## 何时比较设计，何时检查外部规范

- `xumi verify OLD --equiv NEW --yosys PATH` 把 OLD 当参考，检查相同输入下的所有输出位。
  两侧分别解析、展开并展平，允许同名模块有不同实现。顶层输入输出名称、方向、宽度和
  采样时钟、复位必须一致。比较引脚位串；类型、布局、时钟约束与状态代价另查结构差异。
- `xumi diff OLD NEW --equiv --equiv-yosys PATH --json` 在结构差异的 `equivalence` 字段
  提供同一比较，支持 `--old`、`--new` 各自的参数和依赖。对应选项为 `--equiv-target`、
  `--equiv-depth`、`--equiv-timeout`。按 diff 合同，发现反例也算比较完成，退出 0；
  检查结论要读 `equivalence.status`，不能读结构字段 `changed`。
- `xumi verify SOURCE --spec FILE --yosys PATH` 接受一份受信、自包含的 Verilog/SV 文件。
  [参考例](../experiments/stage25/Elastic.v)中，`Reference` 的端口必须与被测顶层匹配。
  `Monitor` 以全部输入和**实际**输出为输入，再驱动两个一位输出 `xumi_trigger` 和 `xumi_ok`。
  三个问题分别求解：输出是否相等、触发时是否满足断言、触发条件能否出现。
  触发条件不会筛掉等价检查的输入。

```sh
"$xumi" verify "$old" --spec experiments/stage25/Elastic.v --yosys "$yosys" --depth 2
"$xumi" verify "$old" --spec experiments/stage25/Elastic.v --yosys "$yosys" --depth 8 --target gates
```

第 2 拍沿前还没有一次受阻的历史。浅窗口中 `checks.equivalence.status` 是 `bounded`，
`activation` 是 `not_reached`，所以 `assertion` 为 `uncovered`，退出 3。
扩展到第 8 拍后，首次触发在第 4 拍沿前，两项检查均为 `bounded`。

## 结果如何解释

`verify` 接收普通编译选项，如 `-P W=8`、`--lib FILE`、`--library KEY=FILE` 与
`--library-root DIR`。每次选一种 `--target sv|v|rtlil|gates`，默认 `sv`。
只有请求求解时才需显式提供 Yosys；`--timeout` 是整个求解进程的秒数上限，默认 120。
`--depth` 取 2～4096，默认 8。增大它会依次求解每个深度。

| 退出码 | 状态与含义 |
| --- | --- |
| 0 | `proved`：组合电路的所有二态输入；`bounded`：同步电路在指定窗口内通过；`sampled`：仅给定向量通过；`generated`：生成激励 |
| 1 | `counterexample`：形式反例；`failed`：重放或计分失败 |
| 2 | `error`：输入、工具、模型或见证错误，例如缺求解器、端口被静默改宽、二态模型含未定义位 |
| 3 | `uncovered`：组合前提不可达、窗口内未触发或采样漏箱 |
| 4 | `timeout`：求解器或进程超时 |
| 5 | `unknown`：求解器未给出唯一结论，或已触发的采样检查缺少所需历史 |

多时钟或带掩码存储可改用 [`--calendar` 的有限路径穷举](stage-152.md)。这里的 Yosys SAT 同步电路入口限制为单上升沿、同步高复位。首拍强制复位，之后复位可再次出现。求解器按第 2 拍
到第 N 拍的**沿前**状态检查，不强设初始寄存器全零，也不覆盖第 N 拍沿后或更长轨迹。
组合电路只有第 1 组 `after`。时钟不能作为数据。锁存器、多时钟、存储器、四态证明、
异步复位、额外形式假设不在此入口范围内。顶层与引脚使用普通 ASCII 标识符，保留
`xumi_` 前缀与模块名 `Reference`、`Monitor`、`XumiCheck`。

每项反例和触发见证都在 `checks` 下保留最早一步、完整输入和 `replay.samples`。
求解后自动用本机解释器核对每个 Xumi 模块的顶层观察值；外部参考与监测器的值取自
SAT 模型。单独的 `verify replay` 读取可信 `xumi-verify-v1` 报告中的**等价反例**，
对照保存的参考值和原版输出。外部断言依赖新的实际值，必须重新运行 `--spec`。
[固定种子与独立计分](../experiments/stage134equiv/trials/README.md)可直接从用户的 JSON
期望值、引脚条件与覆盖箱工作，不运行 Python 回调。

## 隔离结果

以 `7fc754b5` 的 release 程序和 Yosys 0.52，在不挂载仓库、Python 或旧工具的断网环境中，
按[复跑步骤](../experiments/stage134equiv/README.md)检查四种输出。加法器的 17 个二态输入位
全部覆盖；单槽与两种告警导入只覆盖第 2～8 拍。共 8 项组合证明、24 项有界通过、
32 项形式反例。80 条见证（含触发）逐条核对，32 条等价反例全部在不提供 Yosys 的环境中
复现并在修复版消失。另用三种种子核对 15,360 组激励、计分与功能覆盖。
这些结果属于受限验证工具，不能外推到跨域交付或物理时序。

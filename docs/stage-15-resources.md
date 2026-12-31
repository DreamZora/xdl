# 第 15 阶段　工程资源报告

## 验收前登记

[F18 与 F11](language-feedback.md) 沿用[第二轮资源试验](../experiments/round2/resources/README.md)的来源核对和[存储实测](../experiments/stage8b/resources/README.md)的独立判据。补上用户指定的工程、特化、时序与镜像。使用冻结的默认编译器和公开案例。不改核心，不增加默认编译成本，不赋予示例或库名特殊含义。

- 从根目录用 Python 3.10+ 运行 `python3 -m xumi_tools.resources examples/storage/ram.xum --compiler target/release/xumi -P D=3 --synth all`。去掉 `--synth all` 只测源级。带综合的验收使用 Yosys 0.52。
- 按实例累加，按特化保存来源。8 位 RAM 深度 3 → 5 → 3 要恢复原报告，存储 24 → 40 → 24 位，读旧值寄存器保持 8 位，写掩码仍有效。SV、V、字级综合前各查 1R1W，门级应无数组。四路综合后触发器均增加 16 个。另查同名换 ROM 镜像的失效、编译失败与恢复。
- 用 Mac2 检查两个实例共享 Mac1 和 Mul8 定义，展开共 96 位寄存器。乘法器推断以真实单元计。用 Rig 检查两份时序、多个特化与 25 条路径。用 TileQueue 核对八个独立的 2 × 32 位 1R1W。锁存器、跨域同步与异步复位释放另计。通用综合记录组合级数，不能代替器件面积、时序、布线和功耗。
- 用 `--compare` 对照两份有效结果，`--verify-report` 要求当前工程重跑后完全匹配，`--verify-map` 交叉检查外部网表映射。换参数、换镜像、过期映射、错误路径、错端口、不同顶层、报告受损、缺综合工具与编译错误均应有独立反例。失败不得返回成功报告。区分失效范围推断与编译器实测重建。
- 回归命令为 `XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/resource_checks -t .`。分别记录工具版本、实际执行路径、反例、漏项和未验证结论。

## 从工程生成报告

[工具实现](../xumi_tools/resources/__main__.py)对应 `028d20a`，[入口回归](../experiments/resource_checks/test_resources.py)对应 `edd5bbf`。从仓库根执行。单独使用源文件时只需 Python 3.10+ 标准库和 Rust 编译器。工程清单及完整复测需 Python 3.11+。综合另需 PATH 中可用的 Yosys，或用 `--yosys` 指定程序。

```sh
cargo build --release --locked
xumi=target/release/xumi
python3 -m xumi_tools.resources examples/storage/ram.xum --compiler "$xumi" -P D=3 --synth all > target/ram3.json
python3 -m xumi_tools.resources examples/storage/ram.xum --compiler "$xumi" -P D=5 --synth all --compare target/ram3.json > target/ram5.json
python3 -m xumi_tools.resources examples/storage/ram.xum --compiler "$xumi" -P D=3 --synth all --verify-report target/ram3.json
"$xumi" examples/storage/rom.xum --image CODE=examples/storage/rom.hex --emit netmap > target/rom.map
python3 -m xumi_tools.resources examples/storage/rom.xum --compiler "$xumi" --image CODE=examples/storage/rom.hex --verify-map target/rom.map
python3 -m xumi_tools.resources examples/mac/Mac2.xum --compiler "$xumi" --lib examples/mac/Mac1.xum --lib examples/mac/Mul8.xum --synth rtlil
python3 -m xumi_tools.resources experiments/stage14/xumi.toml --compiler "$xumi"
XUMI_COMPILER="$xumi" python3 -m unittest discover -s experiments/resource_checks -t .
python3 -m experiments.resource_checks --compiler "$xumi" > target/resources.json
```

- 源文件模式接受重复的 `--lib`、`--timing`、`--image NAME=FILE` 和 `-P NAME=NUMBER`。清单模式单独使用，先由[工程构建](../xumi_tools/project/build.py)检查依赖锁、包可见性与清单中的测试，再用清单目录下的相对路径重编资源报告，要求 IR 和双 RTL 与工程构建相同。清单沿用工程构建的默认隐式沿模式。
- 两种模式都用一次新的 V1 请求获取 IR、netmap 和四份硬件输出。默认只统计源级状态，仍要求四种输出可生成。`--synth sv|v|rtlil|gates|all` 按实际需求综合完整顶层。标准输出为可重放核验的 JSON。失败时标准输出为空，退出非零，标准错误的 JSON 保留错误码和可用的首条编译诊断。
- `paths` 从顶层逐实例指向 `definitions`。每份定义保留源文件、实参、子实例与声明区间。按 `items` 查对象和端口，`local` 只含本层，`estimate` 按路径累计。同步器、复位释放、锁存器、普通寄存器、存储和读结果状态分别计位。只读存储容量也计入 `state_bits`。这里的状态位是逻辑容量，不能直接换算为触发器。F11 记录读方式、读写域、读延迟、使能和写掩码是否存在，不据此推断实际授权次数或证明冲突行为。
- `generic` 只含已执行的输出，`generic_not_run` 列出其余项。每路保存实际命令和告警。SV、V 在展开后归并位写使能，再查数组。字级和门级直接读入 RTLIL。`raw` 按 Yosys 的存储标识核对每个数组的形状与读写端口，偏差保留在 `bank_mismatches`，`bank_check=different` 不能签为一致。门级已展开，期望无数组。另数实际的 `$mul`，移位加法不会因模块名而记作乘法器。
- `mapped` 从端口检查前保存的设计重新综合，使用 `synth -flatten -noabc` 并检查组合环和残余存储单元。排除层次注记，每级组合单元记一，以触发器和锁存器为界计最长组合级数。该值没有单元或连线延迟。综合后按完整顶层统计，未把跨实例共享或合并的单元分摊到源行。

## 对照与失效

`--compare` 要求基线完整、同名顶层、相同编译器、综合工具、输出集合与流程。当前与基线按实例路径和对象名配对，`edits` 给出前后来源，纯位置变化在 `moved`。改名按删除和新增处理。按源文件、参数、特化与镜像内容列出当前图上的 `direct_paths`，沿父级得到 `affected_paths`。移除的路径也见 `paths` 差异。时序文件、工程键和硬件摘要单列。这里只推断可能受影响的实例，未测量增量缓存命中与真实重建范围。

`--verify-map` 逐份比当前 netmap 与已有 netmap 的规范 JSON 摘要，不能用只含两份 RTL 的 map。`--verify-report` 重新运行并要求报告摘要完全一致，含比较段时必须传同一基线。输入路径写法、显式参数、编译器或工具二进制改变也会使核验失效。摘要用于检查误配和损坏，基线来自可信的本地构建。没有跨用户签名保证。

## 入口反例与范围

[十二项回归](../experiments/resource_checks/test_resources.py)通过。重点核对以下行为。

- 将 RAM 的 `D` 设为零，保留 `E_PARAM` 及参数声明位置。双边沿例报 `E_TARGET`。用旧参数的 netmap 或改错实例路径报 `E_STALE_MAP`。注入错误写掩码、源行或门级输出，内部交叉检查均拒绝。模拟两个写端口时保留期望和实测差异。
- 同名 ROM 镜像换掉中间一字会改变四份硬件摘要，位数与端口计数不变，旧报告报 `E_STALE_REPORT`，非法镜像报 `E_IMAGE`。恢复镜像、回退 RAM 参数都恢复原报告。只改时序预算时四份输出不变，但报告仍失效。修改报告内计数、换顶层、换综合范围、找不到 Yosys 均非零退出。
- 给 Mac1 加一行注释，直接影响 `Mac2.first` 与 `Mac2.second`，六个寄存器只移动行号。按[原复制编辑](../experiments/conv/edits/__init__.py)增加 TileQueue 第九个银行，源级多 64 位，四路综合后的触发器数不变。此处没有复查合并后的逐位别名，原始证据见[银行副本](../experiments/conv/edits/README.md)。把副本读口改为不存在的银行，在第 43 行报 `E_RAM`，修复后恢复复制版的报告。
- [Relay](../examples/stage8c/Relay.xum) 的四条路径共用顶层两条复位释放链。若按每份 IR 声明相加，会将子层接收的释放信号另算 8 位。工具核对实际生成的释放链和输出映射中的域信息。展开合计普通寄存器 52 位、同步器 16 位、释放状态 4 位、队列 32 位。核对 `queue.link$slots` 的 1R1W，门级已展开。

本轮未运行器件布局布线、功耗、波形等价或独立 STA。相关证据分别查[SG13G2 三角映射与时序](stage-15.md)、[FPGA 目标切换](stage-targets7.md)和[存储行为重放](stage-8b.md)。用户提供的独立工程、未见任务与真人修改效率仍未验收。

## 四路实测

[九组逐轮记录](../experiments/resource_checks/results.json)使用 Linux x86-64、Python 3.14.4、冻结的 XDL 0.6.0（SHA-256 前缀 `86616c44124b`）和 Yosys 0.52（`fee39a3`）。[运行器](../experiments/resource_checks/__main__.py)每组交替先后次序做 7 对新进程，分别取源级与加四路综合的报告。每档报告内容在七次运行间完全相同，两档的四份输出、IR、netmap 及源级盘点一致。126 份报告含 252 次独立通用综合，未见端口偏差或工具告警。

多值按 SV、V、字级 RTLIL、直接门级顺序，四路相同时合写。状态含只读容量。末列为源级 / 含综合的进程耗时中位数，单位为毫秒。原始 `samples_ns` 按相同两列保存，从启动命令计到收到全部标准输出，含编译、编解码、文件读取和清单触发的工程测试，外层解析与一致性检查在计时外。测量时同机并行运行其他构建，未控制页面缓存，仅供复现工作量，不能用来判定性能变化。

| 输入 | 路径 / 定义 | 估算状态位 | 触发器 | 锁存器 | 组合单元 | 组合级数 | P50 毫秒 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RAM D=3 | 1 / 1 | 32 | 32 | 0 | 67 / 67 / 67 / 65 | 5 | 97.3 / 533.2 |
| RAM D=5 | 1 / 1 | 48 | 48 | 0 | 110 / 110 / 110 / 113 | 8 / 8 / 8 / 7 | 135.4 / 788.7 |
| ROM | 1 / 1 | 24 | 0 | 0 | 7 / 7 / 7 / 3 | 3 / 3 / 3 / 2 | 220.6 / 683.7 |
| Mac2 | 5 / 3 | 96 | 96 | 0 | 1380 / 1389 / 1392 / 818 | 40 / 40 / 39 / 39 | 153.6 / 3185.6 |
| Rig | 25 / 11 | 190 | 190 | 0 | 434 / 434 / 434 / 427 | 14 / 14 / 14 / 15 | 384.2 / 3866.8 |
| [轮询发送工程](../experiments/stage14/xumi.toml) | 6 / 4 | 70 | 70 | 0 | 159 / 159 / 159 / 161 | 16 | 465.7 / 2226.4 |
| TileQueue | 1 / 1 | 526 | 527 / 527 / 527 / 526 | 0 | 702 / 702 / 702 / 694 | 11 / 11 / 11 / 10 | 403.1 / 3930.0 |
| Relay | 4 / 4 | 104 | 102 | 0 | 130 / 130 / 130 / 111 | 15 / 15 / 15 / 14 | 153.3 / 1145.0 |
| 高透明锁存器 | 1 / 1 | 1 | 0 | 1 | 0 | 0 | 175.7 / 699.4 |

RAM 加深时，前三路组合单元增加 43 个，门级增加 48 个。TileQueue 的八个 1R1W 共 512 位，另有 14 位普通寄存器，前三路在综合后比估计多一个触发器。九组均未观察到 `$mul`，[Mul8](../examples/mac/Mul8.xum) 用显式加法和选择完成计算。该结果无法证明其他工程的乘法器推断率或器件上的 DSP 使用量。

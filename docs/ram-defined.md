# F19　明确空表的初值与首读时刻

[12c 回归](../experiments/stage12c/__main__.py)现在默认使用带初值和读有效状态的
[RAM](../experiments/ram_defined/Ram.xum)与[环形日志](../experiments/ram_defined/ScaleLog.xum)。
同一批 128 次硬件重放全部符合各自的逐位预期。[旧回归](stage-12c.md)仍可用
`--historical-unwritten` 复现 8 次综合后差异。两组工程的上电约定不同，分开归档。

**没有更改 Xumi 的未初始化语义。** 无镜像 RAM 的未写位在解释器与原始 RTL 中仍然未知。
已知的位宽、常量写数据和读寄存器复位都不能为数组指定上电值。只有要求空表的工程
显式提供初值。需要保留未知位的设计仍应当观察已知掩码，并核对实际综合结果。

## 最小原因

在原 3×9 位工程中，写入的两个值 128 和 127 的第 8 位都为零。原始数据位没有初值，
又不可能写入 1。解释器和四种综合前输出在第 2 拍沿后至第 4 拍沿前均读出
`xxxxxxxxx`。综合后的四条路径均读出 `0xxxxxxxx`。显式选择和局部类型两种写法
各出现四条这样的路径，每条恰有四个差异。换成 384 和 127 后可以写入 1，
原[对照](../experiments/stage12c/results.json)保留 36 个状态位，原故障组只保留 32 个。

[缩减例](../experiments/ram_defined/OneBit.xum)只有一个组合读、一个带使能的单比特存储位，
写数据恒为零。[单独运行](../experiments/ram_defined/reduce.py) Yosys 0.52 的 `opt_dff`，
能看到直接门级的 `$_DFFE_PP_` 被替换为常量零。下面每组依次在复位且请求写、
空闲、第一次实际写这三拍的沿前和沿后采样，三组均使用相同的实际写入值。

| 单比特实验 | 优化前 | 只做 opt_dff 后 | 存储触发器 |
| --- | --- | --- | --- |
| 无初值，写数据恒为 0 | `xxxxx0` | `000000` | 1 → 0 |
| 无初值，写数据来自可变输入 | `xxxxx0` | `xxxxx0` | 1 → 1 |
| 显式零初值，写数据恒为 0 | `000000` | `000000` | 1 → 0 |

这项缩减证明门级上单次优化就能造成差异，没有把其他格式的首次变化归给同一个过程。
在需要确定初值时，禁用某一优化或强制保留某个信号都不能建立上电约定。

## 工程改动

只有数据镜像，还会漏掉另一个边界。同步读寄存器在第一个复位沿前尚未赋值。
[独立对照](../experiments/ram_defined/results.json)在原 114 拍上只增加全零数据镜像，
先前受检的 227 个观察点全部一致。把首沿前也纳入比较后，四种输出均为综合前
`xxxxxxxxx`、综合后 `0xxxxxxxx`。因此新工程还要明确读口何时开始提供数据。

- 空表从显式全零镜像开始。对照组不为数据 RAM 绑定镜像，改为在禁止读的条件下，
  经现有写口完整写入三个地址，再打开读口。复位阻止当沿写入、清读结果且保留数组。
- 一位 `seen` 用深度 1 的存储和[零镜像](../experiments/ram_defined/cold.hex)实现。
  `read_now` 观察该位，第一次实际读之前整口输出零。发起非复位读时，
  `write seen(0, 1, re)` 与 `read_old` 同沿提交。沿后立即可见采到的旧字。
  后续禁读保持上次结果，再次复位清零读结果。日志每拍读，更新使能恒为 1。
- 保持外部端口、掩码、读延迟和原输入序列，增加一位状态及整口选择逻辑。
  没有截掉、屏蔽或强制指定某条数据线。高位可写 1 的 384 对照仍应读回 384。
  [独立模型](../experiments/ram_defined/ram.py)先验证原合同中每个已知位，再用完整新预期
  核对实际结果。原模型未知的位置不能用作新比较器的通配符。

该实现要求目标能保存声明的初值，或由外部启动过程建立同等初态。有效位自身也需要
可信的初值。容量数据来自通用网表，未验证 FPGA 上电、ASIC 上电或物理时序。

## 复测结果

提交 `b9a60e4` 缩减触发器，`e81379a`、`a9afa90` 接入默认 RAM 和日志，
`a959d6b` 保留[本轮完整回放](../experiments/ram_defined/stage12c.json)、
[独立对照](../experiments/ram_defined/results.json)和[离线复核](../experiments/ram_defined/test_replay.py)。
使用 Python 3.14.4、Icarus 12.0 和 Yosys 0.52。[原始报告](../experiments/stage12c/results.json)
与本轮报告中的 Quant、Strip、两份旧通道记录一致。

| 工程与条件 | 每种写法拍数 | 四种输出综合前后 |
| --- | ---: | --- |
| RAM，W=8，128 或 127 | 114 | 全部一致，综合后 33 位状态 |
| RAM，W=9，128 或 127 | 114 | 全部一致，综合后 33 位状态 |
| RAM，W=9，无数据镜像，先写满 | 117 | 全部一致，综合后 33 位状态 |
| RAM，W=9，384 或 127 | 114 | 全部一致，综合后 37 位状态 |
| ScaleLog，16×8 位环形日志 | 2,807 | 全部一致，综合后 158 位状态。仍核对两个存储端口、合并前后写口数、逐位掩码和读旧值 |

上述五组两种写法各验 40 条硬件轨迹。剩余 48 条来自原量化与两档分段缩放。
RAM 与日志还在解释器上使用 `--events --known-bits` 逐位对照，明确核对第一沿前。
无效的未复位子模块输出仍按未知位逐位比较。存储工程选 ORC 仍须报 `E_TARGET`。

独立入口另验宽度/深度为 9/1、17/5、65/3 的配置，分别 110、120、114 拍。
四种输出综合前后共 24 条轨迹全部一致。日志故意永久禁止写第 3 位，复现
[第三轮故障](../experiments/round3/scaling/TASK.md)的写入错误。解释器和八条硬件路径
首差同在第 4 拍沿后，`history` 应为 `00001111`，实际为 `00000111`。
所有路径还逐位核对故障模型的完整 2,807 拍，未将命中首差当作全部轨迹一致。
历史未初始化日志的提前差异仍保留在第三轮原档。

## 从仓库根运行

单独导出空表使用默认 Rust 编译器。另跑独立入口需 Python 3.10+、Icarus、vvp 与 Yosys。
离线检查不调用硬件工具。

```sh
cargo build --release --locked
dir=experiments/ram_defined
target/release/xumi "$dir/Ram.xum" --image EMPTY="$dir/empty.hex" \
  --image COLD="$dir/cold.hex" --emit sv
target/release/xumi "$dir/ScaleLog.xum" --lib experiments/round3/scaling/Strip.xum \
  --image EMPTY="$dir/log.hex" --image COLD="$dir/cold.hex" --emit gates
python3 -m experiments.ram_defined --compiler target/release/xumi --json target/ram-defined.json
python3 -m unittest discover -s experiments/ram_defined -t .
python3 -m unittest discover -s experiments/stage12c -t .
```

完整回放沿用 [12c 构建命令](stage-12c.md#从仓库根复测)的四类程序，
分别设置 `old`、`exe`、`typed`、`both`。使用当前源码的三个新编译器时，
分别构建默认、`experimental-local-types` 和 `experimental-local-types,llvm-orc`。
原基线为 `f3d6050`。第二条命令只用于历史反例及原第 18 阶段档案对照。

```sh
python3 -m experiments.stage12c --baseline "$old" --compiler "$exe" \
  --candidate "$typed" --orc "$both" --json target/current-12c.json
python3 -m experiments.stage12c --baseline "$old" --compiler "$exe" \
  --candidate "$typed" --orc "$both" --historical-unwritten --json target/historical-12c.json
```

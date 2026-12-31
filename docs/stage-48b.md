# 48b　整核和坐标旋转的定宽移位与重复

**建议保留四项通用操作，在移位量和共享关系处写清工程意图。** 同一套位操作在两个工程都能减少源码记号且维持原综合成本。最短的处理器写法却多了 106～107 个组合单元。先共享右移链，再让两个读宽度共用一次半字选择，可以消除这笔开销。没有按指令、运算算法或工程名字增加编译器规则。

[预登记与补测](../experiments/stage48b/README.md)固定原顶层、状态、协议和判据。只在临时目录替换 [Core32](../examples/rv32/Core32.xum) 的三个部件和 [Cordic](../examples/dsp/Cordic.xum) 的两个文件。四项操作在旧程序各自触发 `E_CALL`，原写法正常。用同一批最小反例在候选上穷举 8 位输入和 3 位距离，每项 2048 例，重复一项取最高位复制八次。宽度和未知位的其他边界见 [48a](../experiments/stage48a/README.md)。

## 如何表达

- **移位距离由工程约定。** [直接版 ALU](../experiments/stage48b/cpu/Alu32.xum) 先取 `slice(b, 4, 0)`，再算 `shl(a, amount)`。去掉切片会让距离 63 超过字宽，结果为零。允许过宽距离的普适规则不能代替寄存器指令的低五位约定。
- **共享同一条右移链。** [共享版](../experiments/stage48b/cpu/Shared.xum) 把 `arith & bit_at(a, 31)` 补在最高位，做一次 33 位 `sar` 再取低 32 位。逻辑右移补零，算术右移补原符号。与先独立算出两条结果再选择相比，这里把选择提前到了填充位。
- **先决定保留哪些位。** [直接版通道](../experiments/stage48b/cpu/Lane32.xum) 移动整个字再取低半字和字节。[分步版](../experiments/stage48b/cpu/Factored.xum) 先用高地址位选半字，再在该半字内用 `shr(half, 8)` 取高字节。写数据仍用 `shl`。[立即数](../experiments/stage48b/cpu/Imm32.xum) 和通道按需 `repeat` 符号位，去掉十进制全一常数。立即数模块本身从 305 个记号变成 306 个。
- **先补宽再定标。** [角度初始化](../experiments/stage48b/dsp/Cordic.xum) 用 `shr(phase, 14)` 取象限，给 14 位余角前补十个零后左移八位。若在 14 位内先移，结果会被截断。[微旋转](../experiments/stage48b/dsp/CordicShift.xum) 两路共用同一定义，以 `sar(value, amount)` 替代原先四级分层选择。坐标保持 22 位，角度保持 24 位，仍在十六次旋转后提交。初始化所在顶层只省两个记号，微旋转部件从 165 个降至 38 个。

## 成本

各行按 SV、Verilog、字级 RTLIL、门级 RTLIL 排列。记号只数迁移涉及的完整模块，含端口，按编辑器词法过滤空白和注释。CPU 的 `shared` 沿用 `direct` 通道，`factored` 沿用 `shared` 右移器。统计顶层经过 Yosys 0.52 的 `synth -flatten -noabc` 后的组合单元，排除触发器和作用域记录。原始观察和综合各启独立进程。

| 工程和写法 | 记号 | 非空代码行 | 四格式组合单元 | 四格式输出字节 |
| --- | ---: | ---: | --- | --- |
| Core32 显式 | 1165 | 68 | 5396 / 5396 / 5392 / 4955 | 24752 / 37081 / 210047 / 2267557 |
| Core32 direct | 786 | 55 | 5503 / 5503 / 5499 / 5061 | 27522 / 43778 / 221859 / 2364032 |
| Core32 shared | 800 | 56 | 5420 / 5420 / 5416 / 4979 | 27123 / 42516 / 218898 / 2315086 |
| Core32 factored | 821 | 55 | 5396 / 5396 / 5392 / 4955 | 26657 / 41241 / 216191 / 2279721 |
| Cordic 显式 | 759 | 60 | 1161 / 1161 / 1161 / 903 | 4549 / 6856 / 31002 / 405088 |
| Cordic direct | 630 | 54 | 1161 / 1161 / 1161 / 903 | 5185 / 8215 / 33355 / 432156 |

- CPU 六个文件、五个直接子实例，38 个寄存器共 1158 位。四版的组合级数均为 63 / 63 / 63 / 78，触发器均为 1163 / 1163 / 1158 / 1158。SV 和 Verilog 的综合把三位 `phase` 重新编码为八位独热。跨格式比较时要保留这一差别。
- 坐标旋转有两个微旋转实例，5 个寄存器共 74 位，四种输出综合后均为 74 个触发器，组合级数为 30 / 30 / 30 / 34。两个工程所有版本均未出现锁存器。
- [单独综合 SV 部件](../experiments/stage48b/proof.json)可定位代价。分开右移的 ALU 从 1175 增至 1258，共享后回到 1175。通道从 316 增至 340，分步后回到 316。立即数保持 185，微旋转保持 84。整机结果单独测量，不能简单相加。级数没有器件延时和布线信息。
- 两组推荐写法分别少约 30% 和 17% 的源码记号，四种产物反而都变大。参数化展开保留了中间线和位置。这里未计编译延迟、仿真吞吐或人工修改时间。

## 逐拍、故障和等价

[独立模型与旧编译器记录](../experiments/stage48b/baseline.json)、[双引擎结果](../experiments/stage48b/engines.json)、[旧版硬件](../experiments/stage48b/prior.json)和[候选四格式硬件](../experiments/stage48b/results.json)分别归档。第一拍复位前状态未定义，其后检查全部沿前、沿后输出，含再复位。正常轨迹和故障前缀分开计数。故障检查要求同一首差拍、相位、端口、期望值、实际值和输入。每份正常与故障工程都经解释器和显式 ORC，另将四格式在综合前后用 Icarus 重放。RTLIL 经 Yosys 转为 Verilog 后运行。

| 项目 | 每版模型覆盖 | 故障首差 |
| --- | --- | --- |
| Core32 | R3 五份固件，38 种指令，分别无等待与带等待，并加 26 组停止和异常。合计 8044 拍、927 次指令提交，含请求等待 1388 拍、响应等待 1487 拍。另跑 ALU 4160、立即数 117、通道 320 个组合样本 | 取消左移量的低五位约束，显式版等价地让过宽距离返回零。第 95 拍沿后 `rd_data` 从 2147483648 变为 0 |
| Cordic | 5245 拍，297 个不同相位、301 次接受、298 次完成、5 次复位。逐次核对有符号整数旋转和最终高精度三角函数误差，最大余弦与正弦误差分别 1.323241、1.418501 个最低位，均在 2 以内 | 把负坐标改用逻辑右移，显式版等价地去掉符号填充。第 7 拍沿后 `dbg_x` 从 1047779 变为 785635 |

[整机二态证明](../experiments/stage48b/proof.py)另以修复版 SV 为输入。按 IR 的寄存器路径、位宽、时钟和极性逐一定位触发器，将每个 Q 和 D 分别改作同名状态输入和下一状态输出。检查无剩余状态后，对相同输入和任意相同当前状态比较所有外部输出及全部下一状态。三份 CPU 改写和一份坐标旋转改写均等价，六份故障电路均找到反例。首次在 CPU 直接版只优化后求解超出 120 秒，仅做技术映射的试跑也超出 45 秒。正式证明在比较电路上增加 `abc -g simple` 简化后再用 SAT，未把这一步放入面积测量。这里不证明四态等价，也没有重新运行外部 ISA 参考。

## 源位置修复与复测

首版候选 `5f66564` 的生成线同时登记在信号表和网表临时线表。旧检查还要求源位置拼出完整信号名，而生成线应回到 `shl`、`shr`、`sar` 或 `repeat` 调用。[专用检查](../experiments/stage48b/tracking.py)核对普通名字、生成线角色、调用位置、四份输出及其声明。只在名称、行号、位宽和来源均相同的历史记录中合并重复条目。

[配对记录](../experiments/stage48b/compare.json)逐文件比较 `5f66564` 与 `e4f01ce`。六个正常工程和六个故障工程共 48 个产物逐字节相同，两种 RTLIL 的映射各移除 227 条重复登记，其他映射字段相同。正常工程中 CPU 三版分别移除 39、35、31 条，坐标旋转移除 11 条。修复版单独重做了整机 SV 证明。硬件重放和双引擎测量取自首版，未将字节比较当作第二次硬件重放。

从仓库根使用 Python 3.11+。离线只需第一条命令。完整复测用 Clang 和 LLD 21、LLVM objcopy 与 objdump、Icarus、Yosys 及其 ABC，ORC 另需 LLVM 21。下列变量指向本机留存的旧版、候选、叠加 ORC 的候选和修复版。重建可在相应修订用 `cargo build --locked --release`，旧版 `abea642` 取默认特性，两版候选加 `--features experimental-word-ops`，ORC 再加 `llvm-orc`。程序路径可换为绝对路径。

```sh
python3 -m unittest discover -s experiments/stage48b -t .
old=target/p43/default/release/xumi
word=target/p48/word/release/xumi
jit=target/p48/jit/release/xumi
fixed=target/p48/fixed/release/xumi
python3 -m experiments.stage48b.baseline --compiler "$old"
python3 -m experiments.stage48b --compiler "$old" --prior
python3 -m experiments.stage48b --compiler "$word" --jobs 8
python3 -m experiments.stage48b.engines --compiler "$word" --orc "$jit"
python3 -m experiments.stage48b.compare --compare "$word" --compiler "$fixed"
python3 -m experiments.stage48b.proof --compiler "$fixed"
```

默认对照留档。新编译器可加 `--json target/new-48b.json` 另存一次结果，避免覆盖归档。映射配对命令允许修复后的新构建摘要不同，打印新旧程序摘要，同时要求两侧输出与映射各自匹配限定版本。

# 第 17 阶段原工程迁移预登记

冻结在原工程 `f3d6050`。全部是已公开的工程回归，无保留题、真人或新语言收录证据。旧工程和历史结果只读。复制到独立目录，先用旧二进制跑原工程，再用候选跑原工程和改写工程。改写只覆盖下面列出的工程文件并显式传入 [13 的普通库源文件](../stdlib/trial)。复用已有激励、独立算法、外部端口和历史故障，禁止用 DUT 输出生成参考。

| 工程与范围 | 原独立预期及观察 | 改写目标 | 预定负例，拍号从 1 起，未注明均为沿后 |
| --- | --- | --- | --- |
| [RoundRobinTx](../round_robin/oracle.py)，DIV=3，4,104 拍 | 双源队列、半帧复位、背压与 8N1 发送 | 直接替换 Grant 为 XRoundRobin，保留原 FIFO | 反转偏好第 9 拍 source_b 0→1，忽略背压第 6 拍 offer 1→0 |
| [Fft4](../fft/__init__.py)，1,610 拍 | 两级定点 DFT、四种缩放、正负取偶和削顶 | Butterfly8 用 XExtend，Narrow8 保留取偶后改用 XNarrow | 原 truncate 和 wrap，分别第 3、5 拍 spectrum，沿用原 64 位精确值 |
| [Conv](../conv/oracle.py)，6,770 拍 | N3 三层输入和两次中断，核对 512 位部分和、写回及银行引脚 | Quant 用 XExtend 和 XNarrow，保留偏置、乘 3、取偶和时序 | 饱和换成截断。第 144 拍 out_value 127→66，首个越界输出为 (442368 + 128) × 3 / 256 取偶至 5186。另跑原 mixed 层 early_finish，第 2,224 拍 finished 0→1 |
| [Fabric](../noc/oracle.py)，296 拍 | 三源三宿的每拍数据、接受、取消、九种路由 | 四个 Slot 改用 XStored，内部按有效位路由，三个空出口仍必须为零 | fixed 第 2 拍 taken 2→1。另将原 Slot 或新出口的无效值改成保留旧字，第 6 拍 item1 0→1041 |
| [BufferedRle](../rle_fifo/oracle.py)，D=3，4,103 拍 | 原 17 位记录和全部帧，含同值短帧、回绕与取消 | 直接换入 XFifo，不改编码器 | advance_blocked 第 5 拍 valid_out 1→0，merge_frames 第 4,078 拍 ready_in 0→1 |
| [R8](../r8/__main__.py)，原样回归 | handoff、off、串口停钟。保留固件、内存、UART、GPIO、换回及失败恢复检查 | 不改写。外部 GPIO 和上升沿目的钟不满足 XLevelSync 的源寄存器、下降沿目的钟契约 | 错接跨域反馈 E_CDC，换启动指令在事件 32 报 insn 9271→111 |

五个改写工程的正常轨迹在解释器、SV、Verilog-2001、字级和门级 RTLIL 各自综合前后核对。首个复位沿前不作定义，其余每拍沿前和沿后检查全部输出，包括空闲、受阻、取消和无效数据。逐项核对输入输出名、方向、位宽、层次及实际替换，列出通用单元、触发器和源文件增删。Yosys 使用 `synth -flatten -noabc`，不从通用单元推算器件速度。故障在解释器独立执行，要求精确首差和正确前缀。用 12b 对实际差异追溯静态依赖，单列截断或未命中的修改位置。R8 只复跑默认解释器与会话，不声称重跑硬件、ORC 或上板。

从仓库根运行，要求完整 Git 历史、Python 3.12+、Icarus、Yosys，旧版与候选分别用 `cargo build --release --locked` 构建并保留。独立预期和归档单测不启动编译器或硬件工具。`--json` 只接受新文件。报告中的改写成本只计本次对源文件的改动及新增依赖，不据此推断编辑耗时或发布状态。

```sh
out=$(mktemp -d)
python3 -m experiments.stage17 --compiler "$old" --original --json "$out/old17.json"
python3 -m experiments.stage17 --compiler "$new" --baseline "$out/old17.json" --json "$out/new17.json"
python3 -m unittest discover -s experiments/stage17 -t .
```

## 分开复查

轻量复查只需两份编译器，重建顶层签名及 60 个输出文件，逐一比对[基线](baseline.json)和[候选](results.json)中的导出摘要。以候选重建的原工程和改写工程必须与旧版原工程有相同签名。直接编译网络时可看到四处替换，无需先生成或安装库。

```sh
python3 -m experiments.stage17.compatibility --baseline "$old" --compiler "$new"
tmp=$(mktemp -d)
git show f3d6050:examples/noc/Merge.xum > "$tmp/Merge.xum"
"$new" experiments/stage17/trial/Fabric.xum --lib "$tmp/Merge.xum" \
  --lib experiments/stdlib/trial/XStored.xum --emit sv
```

完整回放可加 `--jobs 1` 限制为串行。默认并行三个工程，每个 Conv 最多再并行三种格式。原工程和改写工程由各自临时目录中的文件编译。正常仿真只发输入，负例才给出预期并要求首个错误退出，静态追踪以三个历史采样间隔和 4,096 行为限。完整结果和未测项见[迁移报告](../../docs/stage-17.md)。

给轻量命令加 `--fft-cost` 会额外启动 Icarus 和 Yosys。分别只换符号扩展、只换饱和、两项都换、维持原版，比较 SV 综合单元种类和数量，四种组合都核对综合前后的完整引脚轨迹。

[单弃位饱和修正](../../docs/narrow-fix.md)后，完整命令和轻量命令都默认使用修正后的试用库。轻量复查锁定 `8589ee5e` 的[修正归档](../narrow_fix/current17.json)，FFT 组合单元增量为零。向 `experiments.stage17` 或 `experiments.stage17.compatibility` 加 `--historical` 可加载[原版 XNarrow](../narrow_fix/before/XNarrow.xum)复现原 +48 个组合单元。两份归档都保留，命令只对选定的归档作判断。

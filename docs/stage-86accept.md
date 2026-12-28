# 86 / 90　独立保留工程验收

**SerialPort 的独立 AI 首稿通过，未返修。** 冻结[编辑器](stage-90bench.md) `291db998` 和 [RC2](stage-83.md) 解包静态程序 `d3f70c13` 后，先核对[封存目录](../experiments/stage86projects/holdout/README.md)与 `f1cceafc30f7` 的目录树、文件清单和三份向量，再打开[修改题](../experiments/stage86projects/holdout/MODIFY.md)。独立执行者未参与工具调优，答题时可见工程和预期。先提交[首稿](../experiments/stage86accept/first.py) `f04a165e`，再在副本执行。后续运行均算回放。运行器 `2cfe4e36`，[实测记录](../experiments/stage86accept/results.json) `36c2a8b3`。未修改封存物、工具或判据。

## 首次修改及代价

改六份 XDL。仲裁包按 `b & (!a | service)` 选择 B，A 仅在自身请求且 B 未获选时胜出。发送包用 `service & (source_id == 2)` 翻转偶校验位。两者只在装入沿通过原有的来源寄存器和帧寄存器生效。停顿和发送途中改变服务位不改旧帧。完成旧帧与接收新帧仍可同沿发生，复位优先。无新增状态、流水级、依赖或逻辑键。

原版带锁通过。首稿用旧锁在 `arb/PickCommand.xdl` 被 `E_LOCK` 拒绝，原锁 `3b693d2f` 不变。显式更新 28 拍短测并写锁 `aa4ffce7`，再按新锁通过。原版、修改版、服务恒零各与[独立模型](../experiments/stage86projects/holdout/oracle.py)对照 10,101 拍，逐拍核对接收、完成、来源和线路，首个复位沿前不检查。三条轨迹均接收 779 帧、完成 777 帧、复位取消 2 帧。A/B 接收由 521/258 变为 388/391，服务恒零时全部输出恢复原样。

## 首错和恢复

[回放器](../experiments/stage86accept/replay.py)在同一 V1 进程从原版开始做十次修改，每次都撤销。每步对照同路径新 V1、独立目录落盘后的新 V1 和实际 CLI。行为错例先移除预期跑到首差，核对全部引脚，再以带预期的短测比对首错和首错前的轨迹。另测工程带锁与显式写锁，比较有缓存和干净构建。下表以 1 起算，重建数取 V1 实际重建定义。

| 修改 | 无锁直接入口的首差或首错 | 撤销后重建 |
| --- | --- | ---: |
| B 无条件优先 | 第 2 拍沿后，loaded 和 owner 均由 1 变为 2 | 4 |
| 数据源对调 | 第 3 拍沿后，line 从 1 变 0，来源仍是 A | 3 |
| 原偶校验取反 | 第 11 拍沿后，line 从 1 变 0 | 4 |
| 私有叶缺名、两包同时缺名 | 均先报 `E_NAME`，ResolveTie 第 2 行第 27 列 | 均 0 |
| 删除发送包目录、增加同名候选 | Encode 第 1 行第 8 列，分别报 `E_IMPORT` 和 `E_LIBRARY` | 均 0 |
| 完整首稿及服务恒零 | 两条轨迹通过。首稿重建 6 份，换兼容输入重建 0 份 | 6 |
| 修改版强制 A 优先 | 第 2 拍沿后，loaded 和 owner 均由 2 变为 1 | 6 |
| 修改版让 B 保持偶校验 | 第 11 拍沿后，line 从 1 变 0 | 6 |

- 缺根和歧义在解析时先于锁检查被拒绝。其余八项旧锁均报 `E_LOCK`。对修改版两项反例另用新锁，分别定位到 ResolveTie 和 Encode。显式写锁仅首稿成功，五项行为反例均报 `E_MISMATCH`，两项缺名均报 `E_NAME`。所有失败保留旧锁。
- 双错时，整机先报 `SerialPort.pick.winner.rule`，单包为 `PickCommand.winner.rule`。另将整机与两包的请求反序并发提交给三个独立进程，按请求逐个对照串行结果。发送包定位于 `SendCommand.packet.parity` 的 Even 第 4 行第 22 列。这里验证进程间并发，未试编译器内部并行展开。
- 每次切回都核对原锁、10,101 拍轨迹、四条逻辑导入边、来源图、签名、IR、双 RTL、映射和时序报告。工程缓存均复用三单元，与无缓存构建完整报告及产物一致，仅剔除缓存状态。四项名称或来源错误撤销后 V1 复用原执行计划。

[实际 LSP](../experiments/stage86accept/lsp.py) 的 `process`、`snapshot`、`persistent` 各 11 例、549 条回复，除临时根路径外逐条与每例独立启动的 `process` 对照。计数含诊断清除与文档符号回复，不含初始化和退出。八项源码改动在同一服务中逐一装入、撤销、关闭，文件和锁不变。双错撤销第一处后出现第二处。首稿六文件逐一装入，前五步接口暂不匹配，首次 `E_PORT` 在顶层第 8 行第 73 列，最后一步清空。行为反例可通过静态检查，靠仿真检出。

清单与测试向量不能作为未保存缓冲区打开。缺根和歧义用各自清单副本启动，再在内存中修复导入、撤销、重修。首次修复探针误用别名 Check，报 `E_IMPORT`，改用声明名 Checks 后通过。另在预设双根下仅打开内存候选即报歧义，关闭恢复。V1 初探用相对覆盖路径触发 `E_REQUEST`，正式回放传绝对路径。两项探针错误均未改动首稿。

## 硬件和复测

[实体检查](../experiments/stage86accept/hardware.py)核对四种输出与 netmap、层次和端口。三套输入各经四路综合前后回放，共 24 次。每次核对 10,100 次沿前和 10,101 次沿后输出。RTLIL 两路先由 Yosys 转为 Verilog。服务恒零与修改版共用相同硬件，结果与原版一致。

| 输出 | 原版组合单元 | 修改版组合单元 | 两版触发器 |
| --- | ---: | ---: | ---: |
| SystemVerilog、Verilog、字级 RTLIL 各自 | 79 | 84 | 21 |
| 门级 RTLIL | 62 | 67 | 21 |

21 位为来源、接收、完成各 2 位，剩余计数 4 位，帧 11 位。组合单元按 Yosys `synth -flatten -noabc` 统计。未测物理面积、时序、编辑耗时或真人效率。本组只验收上述冻结工具的功能，后续据此调优须另选保留题。

从仓库根运行。实测 Python 3.14.4、Icarus 和 vvp 12.0、Yosys 0.52（`fee39a32`）。完整复测须将匹配工具加入 PATH，另可加 `--skip-hardware` 仅验工程、模拟和编辑器。离线检查不调用编译器。

```sh
python3 -B -m unittest discover -s experiments/stage86accept -t .
python3 -B -m experiments.stage86accept --compiler target/p83build/one/dist/kit/xdl --check
```

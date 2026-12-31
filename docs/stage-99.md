# 第 99 阶段　把工程搬到仓库外再改

[复制标定表](../experiments/stage99/README.md)或[流量台账](../experiments/stage99/apps/ledger/README.md)，拿一个 `xumi` 和显式输入就可以编译与解释仿真。**两项工程各跑四种版本组合，524 拍全部符合独立预期。** 扩展目录决定逻辑模型和可选的器件实现。工程工具负责选版，源码只写逻辑键。

## 按需要选入口

| 需要 | 选择及代价 |
| --- | --- |
| 常用定宽计算、掩码或延迟 | [标准库索引](../stdlib/README.md)。把标准库根明确交给 `--library-root`，先看组件的时序和位宽 |
| 把一次完成的 APB 访问转成一次本地读写 | [试用的 io.apb](../experiments/stage97/protocols/apb/README.md) 中 `endpoint`。按宽度例化，组合逻辑，地址、等待、错误与复位策略由上层负责 |
| 换标定方式或计费粒度 | [sensor.scaling](../experiments/stage99/apps/calibrator/lib/) 或 [meter.tariff](../experiments/stage99/apps/ledger/lib/)。分别选一个用户根。两类均不加状态，由调用方保留偏移或计数 |
| 选择器件组合单元 | [panel.cells](../experiments/stage99/cells/) 经 `--extension` 接入。指定 `--device panel` 才替换 RTL 实现。输入报警都成立时置位选 1.0.0，任一成立时置位选 2.0.0 |
| 跨文件改名、诊断或查波形 | [未保存编辑](stage-99-editor.md)使用可选编辑服务，[首错定位](stage-99-wave.md)使用独立测试台和波形工具。普通编译及解释不加载这些工具 |

## 怎样确认没有读错版本

[外部构建](../experiments/stage99/Makefile)第一次运行时写三类输入。源码锁取实际解析的 `source-graph`，将工作目录内的绝对路径改为相对路径。扩展锁使用原生 `--emit extension-lock`。标定工程另存 ROM 原文。搬迁时只带输入和锁，换到带空格的新目录重新编译。每种组合核对来源、签名、四种逻辑输出和 netmap、器件双 RTL 与绑定。构建工具还核对源码和镜像，直接传 `--extension-lock` 只保护扩展。

下表按[标定参考](../experiments/stage99/apps/calibrator/oracle.py)和[计费参考](../experiments/stage99/apps/ledger/oracle.py)分别计算。四组使用相同输入。标定的第 26 拍读取地址 0 的 1，第二次写偏移时只有一项报警。计费的前两笔长度 3、5，第二笔仅 CRC 错。一个端口的变化不足以判断全部版本。

| 用户库 + 器件 | 标定第 26 拍，偏移 / 读数 | 台账第 7 拍，字节 / 包数 |
| --- | --- | --- |
| 1 + 1 | 255 / 0 | 8 / 2 |
| 2 + 1 | 255 / 2 | 12 / 2 |
| 1 + 2 | 5 / 6 | 3 / 1 |
| 2 + 2 | 5 / 252 | 4 / 1 |

- [实测结果](measurements/stage-99/offline.json)中，标定每组 82 拍，台账每组 49 拍。每组分别在主机与断网隔离环境执行，隔离时只读挂载程序、工程输入和必要运行库。没有 Python、项目仓库或构建工具。仿真、四种逻辑文件、映射、绑定双 RTL 和绑定报告内容相同。两套工程最后都能带原锁恢复首版全部八份产物和轨迹。
- [外部数字回放](../experiments/stage99/physical.py)分别按 Verilog 2005 和 SystemVerilog 2012 独立解析绑定 RTL 和对应器件模型，核对实例连接、实际引脚、输出中的行列位置及沿前沿后全引脚行为。每种格式共 1,040 个采样点，首拍只查复位后。四种通用输出在这两套工程只验生成与映射。这些模型只描述本例的数字逻辑。
- [拒绝用例](../experiments/stage99/__main__.py)共 21 项。撤掉协议根或扩展目录时，同目录的同名文件未被采用。并列两个用户根报 `E_LIBRARY`，并列两个同名扩展报 `E_EXTENSION`。换用户根、改 ROM 被外部锁拒绝；换扩展或只改物理模型报 `E_LOCK`。私调 `scaling.adjust` 报 `E_VISIBILITY`。输出侵占待建库目录时在写文件前拒绝（F48）。原锁目录不能被覆盖。
- 台账初版试图把同步复位接入 `ready_in` 的组合逻辑，收到 `E_RESET`。修正为直通就绪，复位仅控制状态。第 36 拍就绪与复位同沿时两个计数均清零。使用新锁跑旧向量也能发现行为变化，[示例](../experiments/stage99/README.md#升级和回退)保留第 7 拍期望 6、实际 252 的定位与回退步骤。

## 编辑和故障追踪

[编辑回放](stage-99-editor.md)对照真实 LSP 服务、常驻 V1 和落盘冷建。320 步含 107 次预期拒绝，另 213 步各入口逐拍一致。改名只改声明与模板调用，保留字 `accept` 在预览阶段拒绝（F17）。空闲一秒的私有脏页无增长（F56），长时证据见[驻留复核](stage-90active.md)。[多包和镜像](stage-90a.md)原来的 11 个故障用例也全部通过（F28、F51）。

[打帧的首错](stage-99-wave.md)位于顶层输出。借助 IR、映射和实际波形反查到漏掉有效输入的更新表达式。交换两个特化参数后，出错拍不变，实际调用点切换（F04）。旧映射和被替换的输出均被拒绝，两份旧错误包仍可在空目录重现（F61）。该题捕获普通多文件设计；带扩展包的 V1 请求不支持 `capture`，复现扩展问题要保留显式目录和锁。

## 复测

判据 `3a962398`，APB 库 `b9c5dff8`，两套工程 `36d8e06f` 和 `23429126`，验收 `ab8d0a31`。外部工程结果使用开发版 `target/release/xumi`，另以静态预演包 `a3092d35` 通过同一核对。实跑要求 Linux、Python 3.11+、GNU Make、jq、cmp、readelf、bubblewrap、Icarus 与 Yosys。这里的 Python 驱动用于独立验收。

```sh
source target/p38/env.sh
x="$PWD/target/release/xumi"
python3 -m experiments.stage99 --compiler "$x" --check
python3 -m experiments.stage99.wave --compiler "$x" --check
python3 -m experiments.stage99.editor --compiler "$x" > target/stage99-editor.json
XUMI_EDITOR_COMPILER="$x" python3 -m unittest experiments.stage90editor.test_packages experiments.stage90editor.test_capture
```

## 7348fd8b 静态候选复验

直接使用 `target/stage103/final/kit/xdl`。候选清单的修订为 `7348fd8b`，程序仍自报 `xdl 1.0.1`。从仓库根运行：

```bash
set -eu
source target/p38/env.sh
x="$PWD/target/stage103/final/kit/xdl"
python3 -m experiments.stage99 --compiler "$x" --check
python3 -m experiments.stage99.wave --compiler "$x" --check
python3 -m experiments.stage99.editor --compiler "$x" > target/stage99-editor-103.json
XDL_EDITOR_COMPILER="$x" python3 -m unittest experiments.stage90editor.test_packages experiments.stage90editor.test_capture
jq -se 'map(del(.memory_kib, .repeated_ns) | .edits[] |= del(.first_ns, .notifications_ns, .correct_ns)) | .[0] == .[1]' \
  docs/measurements/stage-99/editor/live.json target/stage99-editor-103.json
```

两份 `--check` 均与原始记录逐项相同。外部两工程的 8 种配置、524 拍、21 项拒绝和回退通过，隔离环境只挂载静态程序与输入。绑定双 RTL 各核对 1,040 个采样点。两套帧长的第 4 拍首错仍能分别查到左路和右路，修复后各通过 161 拍，空目录能重放两份原始故障。多包和镜像的 11 项测试全部通过。

[静态候选的编辑记录](measurements/stage-99/editor/7348fd8b.json)扣除用时与进程资源数据后，与[原记录](measurements/stage-99/editor/live.json)相同。320 步中仍有 107 次预期拒绝，常驻和冷建各核对 120,191 拍。101 组编辑中，首错、三路修复后首次正确执行、两路撤回后首次正确执行的 P50 分别为 0.962、4.106、2.364 ms，较原采样增加 0.258、0.659、0.462 ms。两次记录均未独占机器，也未交错配对，不能归因于候选变更。空闲一秒后服务和编译器 PSS 分别为 12,366 和 2,262 KiB，两个进程的私有脏页、文件描述符与 CPU 滴答数在该秒均未增加。

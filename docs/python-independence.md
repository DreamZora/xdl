# 用一个 xumi 完成工程操作

从当前源码构建一次，日常操作直接运行 `xumi`。在仓库根试下面三个命令，不需要 Python、Scala 或 EDA：

```sh
cargo build --locked --release --bin xumi
x=target/release/xumi
"$x" project experiments/stage14/xumi.toml --locked
"$x" catalog check --std --library-root stdlib
"$x" examples/std/dispatch.xum --library-root stdlib --sim examples/std/dispatch.jsonl
```

`project` 按清单检查工程锁并运行测试。`catalog` 核对 7 个库、40 个公开组件和 55 份源码。最后一条通过九拍命令分发，两个接收端分别确认同一项。标准库随包带源码；第三方库、目标包、工程输入和选用的第三方程序仍由调用者提供。

## 当前开发版新增操作

用 [`xumi implement`](stage-175.md) 直接生成 FPGA 镜像。以[第二家器件](stage-181.md)为例，解出[对应修订的数据包](../.github/targets/README.md#原生镜像的数据与解码判据)，把 `DATA_ROOT` 指向解包根：

```sh
p=experiments/stage181
xumi implement "$p/pulse_count.toml" --device-data "$DATA_ROOT/ccgm1a1-fbga324" \
    --pins "$p/native/pulse_count.pins.json" --out counter-1
```

工程方不运行制包器，也不安装 EDA 或 Python。数据包制作和镜像的独立核验是另外两个任务。生产入口没有执行工具或获取依赖的权限开关。只做设计和仿真则连这个数据包也不需要。

用 `xumi device check DIR` 检查[具名器件](stage-184-device.md)，`xumi device compile DIR --out packed` 交出可搬移包。用 [`device inspect`](stage-196-inspect.md) 按位、开关或站点查源。模型齐全时可在 `implement` 加 [`--opt timing-2`](stage-185-hardware.md) 等九档选项，查获选、次选及淘汰理由。连续修改同一器件用 [`implement --session --device-data DIR`](stage-193.md)；每次指定新输出目录，跨进程复用另传 `--resume`。见[两套解包程序的物理复验](../experiments/through197/kits/README.md)。

[工程配置](stage-173.md)可以只取[简短回执](stage-174.md)，进一步查询[草稿影响](stage-176.md)、[采集波形](stage-177.md)、[多钟反馈](stage-178.md)、[类型化接线](stage-179.md)及[层次参数交付](stage-180.md)。常驻进程可请求[特化片段复用](stage-182.md)。核验入口见[两套解包程序](../.github/tests/systems/README.md)。

[用两版解包程序联验](../experiments/through172/README.md#用解包程序复验-166172)：`expand --config` 从同一张表生成硬件与 C 头，`wiring emit … chain` 生成显式连接，`export` 交付固定 RTL 或参数化 SV。下游可只用自己的仿真器和综合器。示例在宿主做独立对照，运行这些命令不需要脚本。

[两套解包程序](../experiments/through165/README.md#用两套解包程序复验)都能从 [`explain`](stage-157.md) 取出可运行示例，用 [`editor edit`](stage-162.md) 预览跨文件修改，再用[常驻审阅](stage-159.md)或 [`assist --review --compact`](stage-160.md) 查首差。要核对实际更新，用[带轨迹的 `trace`](stage-161.md)；检查测试质量用 [`mutants`](stage-163.md)，把漏检记录交给[按意图选择测试](stage-164.md)。只有显式指定 `--yosys` 的求解步骤需要另备 Yosys。

[解包联验](stage-156.md)覆盖 [`bench`](stage-146.md)、[`memory select`](stage-149.md)、[`wiring plan` 与 `emit`](stage-150.md)、[`verify --calendar`](stage-152.md)、[`project --matrix`](stage-153.md)、[`compat`](stage-155.md) 和 [`assist --review`](stage-156-assist.md)。均由同一程序直接运行。显式选择外部宏或[目标任务](stage-154.md)前须审阅输入和工具路径。

## 怎样查当前状态

[第 143 阶段](stage-143.md#用解包程序复验)增加 129 位、512 位命令派发的隔离运行和高位故障恢复。使用原有 `--sim`、`--events` 入口，带 LLVM 的版本可加 `--engine orc`。

[第 142 阶段](stage-142.md)用默认和静态 ORC 两套解包程序复核标准库、原生存储生成、显式多钟回放和跨文件编辑。见[分组复测](../experiments/through142/README.md#用解包程序分组复测)。

第 136 阶段开发版 `d2fe2bf1` 在 Linux x86-64 用[实际解包程序](stage-136.md)验证。以 `cf147b92` 的 [26 个旧命令](../xumi_tools/__main__.py)为起点，每个命令对应的用户操作都有原生入口。旧前缀 `python3 -m xumi_tools` 换成 `xumi`，不再传 `--compiler`。下表按实际任务列出变化，最后一列对应[分组复测](../experiments/through136/README.md#用解包的同一个程序复测)。旧工具和历史归档仍按各自版本复现，不把旧脚本当作新程序的运行依赖。

[核心 CLI](../src/main.rs)直接接受源码、参数、库根、扩展目录、镜像与时序约束。`--sim`、`--events`、`--session-v1`、故障重放、四种输出和映射核验不要求外部工具。[静态 ORC](stage-7d3.md#静态单文件构建)编译适用的仿真计划；[RAM 和显式事件](stage-141-hold.md)也可显式选择 ORC。`--engine orc` 超出支持范围会明确报错。

## 逐个入口如何替代

### 工程、源码库与编辑

| 原生入口 | 操作与边界 | 复测组 |
| --- | --- | --- |
| [`xumi catalog`](native-catalog.md) | `list`、`show`、`check`、`select` 列举公开成员、核对签名与镜像、导出命令行或 TOML 绑定。`--type 'T=sint[17]'` 覆盖目录的展示样例，不改变编译规则 | 验收包、`static` |
| [`xumi vendor`](stage-126-vendor.md) | 用指定缓存和 `vendor.lock` 离线安装。只有 `--fetch`、`--write-lock` 请求取回才需要 Git。旧锁、两种对象格式、回环 HTTPS、缓存损坏与写锁回滚分别验收 | `sources` |
| [`xumi project`](stage-131-project.md) | 直接用 `xumi.toml` 构建、选单元、检查传递依赖和目标、验锁、运行测试与缓存。`--inputs` 只列输入，不能代替构建 | `sources`、`static` |
| [`xumi regmap`](stage-131-regmap.md) | 显式寄存器表生成电路、C/C++ 头、Rust 接口、地址表和预期；复核读清、写一清零、等待和非法写。编译客户程序只用于验收 | `data` |
| [`xumi editor`](stage-136-editor.md) | `fmt`、`--check`、`--write` 和 `lsp`。服务内执行诊断、UTF-16 定位、导航、改名预览、未保存差异和撤销，不再传 `--compiler-session` | `sources` |

### 数据布局与自动生成

| 原生入口 | 操作与边界 | 复测组 |
| --- | --- | --- |
| [`xumi wiring`](stage-126-wiring.md) | `check` 比对显式 `origin`、`links` 与真实别名链，检查同型错接。`layout` 生成位段布局 | `stream` |
| [`xumi records`](stage-130-records.md) | `export`、`codec`、`connect`、`check` 处理外部字段表，检查位序、符号和具名槽；不注入共享声明 | `data` |
| [`xumi enums`](stage-130-records.md#从操作码生成译码器并核对来源) | 显式编码表生成普通或紧凑译码器，核对保留码、来源映射及被改写的产物 | `data` |
| [`xumi topology`](stage-131-generation.md#拓扑表分清静态切片和运行期选择) | 从源码行查模板坐标。`generate` 从表构造不等长布局、转置和运行期选择，拒绝越界与过期输入 | `data` |
| [`xumi expand`](stage-131-generation.md) | 展开 `.xum.in` 并生成坐标表。用 `--compile` 检查调用，用 `--check` 对照现有产物，失败不覆盖原稿 | `data` |

### 诊断、验证与差异

| 原生入口 | 操作与边界 | 复测组 |
| --- | --- | --- |
| [`xumi properties`](stage-134-properties.md) | 历史、期限、假设、覆盖、跨域有序交付与内部探针。支持独立导出检查器；显式选择 Yosys 求解或 Icarus 核对探针 | `proofs`、`static` |
| [`xumi contracts`](stage-134-contracts.md) | 按有效位匹配、保持、完成、取消、排空和顺序检查。旧故障前缀绑定原检查器，用相同故障和完整输入重新捕获 | `proofs` |
| [`xumi trace`](stage-128-trace.md) | 从一位信号或首差查询上下游、相邻拍和实例来源。拒绝过期映射，区分静态依赖与实测值 | `behavior` |
| [`xumi assist`](stage-128-trace.md) | 对照草稿、工程锁、镜像和基线身份，修复后重放完整轨迹 | `behavior` |
| [`xumi ranges`](stage-129-ranges.md) | 从已检查 IR 求有界值域、补码溢出与取偶见证。区分有意回绕、预算不足及未知 | `resources` |
| [`xumi resources`](stage-129.md) | 按实例盘点资源、核对映射与报告、检查工程预算。只有要求实际综合才需要 Yosys | `resources` |
| [`xumi verify`](stage-134-equivalence.md) | 对照设计或外部规范；显式 Yosys 做四种输出的 SAT 检查。`stimulus` 和 `score` 可独立使用，反例可交给 `replay` | `proofs` |

设计内的 [`verify`](stage-127.md) 由 `xumi FILE --verify --sim FILE` 或 `--events FILE` 执行，和上表的 `xumi verify` 不同。用 [`xumi diff`](stage-136.md#同一次改动的五类证据) 比较结构、行为、综合、等价和物理结果。`changed` 指结构，不能当成电路是否等价的答案。

历史库 [`observe`](../xumi_tools/observe/__init__.py) 的采样、有效位和完成等检查用 `contracts --observe`。`verify.trials` 改用[声明式计分表](../experiments/stage134equiv/trials/README.md)，`replay.writes` 改用 [JSON 写入记录](stage-135-replay.md#从接受验证到实际写沿)。独立参考提供数据或硬件规范，不在编译器中执行用户的 Python 回调。

### 外部实现、执行与时序

| 原生入口 | 操作与边界 | 复测组 |
| --- | --- | --- |
| [`xumi process`](stage-129-tools.md) | `run`、`verify`、`publish`、`replay`。分开记录超时、信号、旧产物和退出 0 但日志含错误的情况 | `resources` |
| [`xumi mapping`](stage-135-mapping.md) | 用显式目标和 Yosys/ABC 映射，检查 RAM、乘法、单元引脚和报告。`--check` 重建后比较 | `devices` |
| [`xumi extensions`](stage-133-packages.md) | 检查扩展闭包及锁，显式授权单项任务。`--check` 从受信清单重建并核对交付，不运行旧记录中的命令 | `ip`、`devices` |
| [`xumi bind`](stage-133-bind.md) | 导出逻辑与物理 RTL、引脚来源和绑定，显式选择独立模型及 Icarus 回放。只跑 `--device --sim` 仍是 Xumi 行为 | `ip` |
| [`xumi rtl_ip`](stage-133.md) | 用 Yosys 查外部 RTL 参数和引脚，以 `--instance` 指定替换路径。有模型可对照 Xumi；无模型用 `--cosim` 和外部预期 | `ip` |
| [`xumi replay`](stage-135-replay.md) | 用实际映射网表和模型核对事件、引脚与写入落地，保留首差及版本信息 | `devices` |
| [`xumi timing`](stage-135-timing.md) | 直接导出约束，或用目标、Liberty、Yosys、ABC、OpenSTA 核对生效时钟、端点、工艺角和负裕量。报告为 `xumi-native-sta-v1` | `devices` |
| [`xumi clockpaths`](stage-135-timing.md) | 复用映射与 STA 读取器，逐段核对跨域端点和例外；时钟关系未决不能按正裕量签收 | `devices` |
| [`xumi coverage`](stage-135-coverage.md) | 核对模型、布线后端点和凭据。显式开启展开才调用 Icarus 与 Yosys；区分漏脚、缺模型、黑盒与已展开 | `coverage` |

## 扩展任务与锁

旧的 9 份清单中，7 份按版本共声明 18 个脚本入口，另两份 [ice40.register](../extensions/ice40/register/package.toml) 和 [xilinx.xc7](../extensions/xilinx/xc7/package.toml) 只提供数据。现在显式选择[七个原生包](stage-135-packages.md)，用 `xumi extensions --extension DIR --locked FILE --trust --run 包名:任务` 运行。分开两种 I/O 方言后共有 19 个任务。两个[旧简称](../xumi_tools/legacy.py)可作为 `--run` 的参数，不沿用 Python 位置参数。

- `iceio` 对应 `ice40.io:replay`，另一方言用 `ice40.io:replay_sv`。用 `--param top=bench` 指定测试台顶层，第一沿的 0 和 X 按原始模型分别核对。
- `iceproduct` 对应 `ice40.product:place`。`--param layout=auto`、`cluster`、`dual` 分别选自动、固定和双 8×8 模式。[包配置](../experiments/stage135packages/product/README.md)定义引脚、时序和器件上限。`build` 检查显式指定的 nextpnr 成品；编译第三方工具属于环境准备。
- `ice40.ram` 核对实际硬块、初值、写沿和时序弧。`ihp.sg13g2` 的三个版本各自运行单钟、同步链和双钟任务。`lab.pll` 分开检查数字模型及 OpenSTA 的派生时钟。

[旧版锁](stage-133-packages.md#一个清单只用一种任务合同)仍能核验。原生任务清单使用 `schema = 2`，切换时先审阅，再新建锁。旧脚本不能通过 `--trust` 被自动执行。执行外部工具需可信输入、工具和 Linux 进程监督环境；仅解析清单、编译和解释无需这些工具。

## 验收与发布

按[合并验收](../experiments/through136/README.md)对每个组测试实际产物、首差、拒绝与恢复。普通操作清空环境、断网，不挂载仓库、Python 或全局缓存。明确选用的工具及其运行文件单列；联网取回只使用受控回环地址。宿主可用 Python 驱动隔离与独立参考。发布前须按[验收单](release-checklist.md)重新核对该次解包程序，不能借用其他版本的结果。

# 一个 xdl 覆盖全部用户操作

**验收单位是用户要完成的操作。** 例如，只拿到一份 `xdl.toml`，能否检查锁并构建项目？若用户还得先运行 Python 提取文件列表，即使编译本身已由 Rust 完成，工程构建仍未通过。按[协作规则](../AGENTS.md#根本规则)，所有正式功能都要能从一个 `xdl` 进入，不能要求安装 `xdl_tools`、内嵌 Python、手工预生成中间文件或另装 XDL 专用辅助程序。

## 怎样查当前状态

- **已能直接运行。** [Rust CLI](../src/main.rs)读取显式源码、库根、扩展目录、镜像和约束，执行检查、解释和四种输出；支持逐位未知值、常驻请求、错误包重放和映射核验。[结构差异](stage-113.md)比较两个工程，[静态 ORC](stage-7d3.md#静态单文件构建)可在同一个程序内加速适用的仿真。编译时取得的依赖和运行时所需的文件分开列。
- **迁移起点。** 在 `cf147b92` 核对了 [26 个分发命令](../xdl_tools/__main__.py)、[两个兼容名](../xdl_tools/legacy.py)和下列可直接调用的库能力。表中“原生基础”只说明已有机制；右列列出原生入口还要完成的实际任务及反例。阶段是[交付责任](roadmap.md#第-125-至-136-阶段)，不是通过证明。分批迁移期间，原有 Python 用法继续保留。
- **首批迁移。** 第 125 阶段的[原生目录](native-catalog.md) `xdl catalog check --std --library-root stdlib` 已能直接核对 6 个库中的 22 个公开签名。目录清单与源码来自显式根，不再需要从 Python 包定位标准库。`list`、`show`、`check`、`select` 是同一工具的四个动作。

## 逐个入口如何替代

左列是 `python3 -m xdl_tools` 后的现行命令，链接指向具体实现。除明确列出的外部工具外，目标路径只接收用户输入和明确提供的依赖。

### 工程、源码库与编辑

| 入口 | 原生基础 | 待交付或核对的操作 | 阶段 |
| --- | --- | --- | --- |
| [`catalog`](../xdl_tools/catalog/__main__.py) | [已原生验收](native-catalog.md#兼容与隔离验证) | 列出公开模块、按参数和镜像查看签名、批量检查、输出绑定参数或 TOML。验证重名、私有成员、路径空格和合法未测参数 | 125 |
| [`vendor`](../xdl_tools/vendor/__main__.py) | 只消费显式依赖，不替工程选版 | 由工具子命令按清单和 `vendor.lock` 离线安装；显式取回才使用 Git。缓存缺失、内容改变均报错，普通编译不联网、不查缓存 | 126 |
| [`project`](../xdl_tools/project/__main__.py) | 单次构建、源码依赖图、镜像与扩展锁 | 直接读 `xdl.toml`，核对工作区、单元、传递依赖、目标、工程锁、选择构建、测试和跨进程缓存。换库或改镜像不能复用旧结果，失败不得写新锁 | 131 |
| [`regmap`](stage-123.md) | 生成后的普通 XDL 已可直接编译 | 从寄存器表直接生成 XDL、C/C++ 头、Rust 模块、地址表和激励；按读清、写一清零、等待、重叠和非法写核对软件与引脚。C/C++ 和 Rust 编译器仅供测试消费者 | 131 |
| [`editor`](stage-124.md) | `--session-v1` 的未保存输入、增量重建和磁盘工程 `diff` | 原生格式化、检查、写回与 stdio LSP。核对 UTF-16 定位、诊断、符号、引用、改名、未保存硬件差异、陈旧请求拒绝及撤销。编辑器插件不承担分析 | 136 |

### 数据布局与自动生成

| 入口 | 原生基础 | 待交付或核对的操作 | 阶段 |
| --- | --- | --- | --- |
| [`wiring`](stage-106.md) | `connect` 检查字段兼容和方向 | 核对独立接线合同、别名背后的 `origin` 和整组 `links`，识别同型互换；保留按表生成位段布局。不能从可连接推断接对了来源 | 126、130 |
| [`records`](../xdl_tools/records/__main__.py) | 具名记录、载荷形参、`pack` 和逐字段连接 | 保留显式外部表的字段导出、编解码、具名槽连接与现有调用检查；核对位序、符号、字段来源以及同宽错序。不得恢复隐式声明共享 | 126、130 |
| [`enums`](../xdl_tools/enums/__main__.py) | 原生枚举与 `enum_valid` | 由显式编码表生成译码器和来源映射，复查紧凑与普通版本；保留码、重复编码和被改写的映射必须可查 | 130 |
| [`topology`](../xdl_tools/topology/) | 静态坐标、形状和展开名 | 由生成行定位模板坐标；覆盖 `Layout`、`RuntimeIndex`、低位优先拼接的工程用途。核对转置、非整幂、越界与过期记录 | 130、131 |
| [`expand`](../xdl_tools/expand/) | 静态生成和编译期列表 | 直接处理受限模板和参数、取回生成源码与坐标并检查调用。缺输入、展开超限和构造错误必须指回模板；无需预先运行生成脚本 | 131 |

### 诊断、验证与差异

| 入口 | 原生基础 | 待交付或核对的操作 | 阶段 |
| --- | --- | --- | --- |
| [`properties`](stage-118.md) | 解释器有沿前、沿后和事件采样 | 断言、假设、覆盖、期限、历史和稳定性先进入原生检查；再支持内部观测、事务与多钟。可选 Yosys 形式检查和 Icarus 外部观测分别复核。区分未触发、有界、已证、超时与反例 | 127、134 |
| [`contracts`](../xdl_tools/contracts/) | `--sim`、`--events`、错误捕获与重放 | 检查反压保持、交付、取消及次序，重放带检查规则的故障。原生错误包与脚本保存的合同包不可混读；同时沿、复位和未排空分别判定 | 127、134 |
| [`trace`](../xdl_tools/trace/) | IR、源码坐标、映射和首错 | 从信号、位或首差沿前后追上下游与相邻拍，保留实例来源。候选依赖不是实测值；过期映射须拒绝 | 128 |
| [`assist`](../xdl_tools/assist/) | 会话覆盖、首差与结构对比 | 对原工程和未保存替换运行共同激励，核对观察点、差异组、基线身份、故障包及修复后完整轨迹。工作区清单随 `project` 联验 | 128、131 |
| [`ranges`](../xdl_tools/ranges/) | 位宽、符号、类型错误及有界常量求值 | 对已检查 IR 交付取值域及越界见证，保留有意回绕、假设、取偶和有符号解释。预算不足不能判安全 | 129 |
| [`resources`](../xdl_tools/resources/) | `xdl diff` 提供结构量及寄存器距离 | 单设计清单、真实综合、报告比较、身份与映射核验；将[独立综合对照](../experiments/stage113/synth/README.md)纳入原生可选路径。Yosys 只在请求综合时使用 | 129 |
| [`verify`](../xdl_tools/verify/) | 逻辑导出及解释器复跑输入 | 在四格式上对照外部参考及监测器，支持显式 Yosys SAT 检查；保留定种子激励、计分与功能覆盖。属性成立、等价和空触发必须分开 | 134 |

[`observe`](../xdl_tools/observe/__init__.py) **是 Python 库，不是第 27 个 CLI**。第 127、134 阶段须覆盖[采样与有效位匹配、保持、完成、排空及取消](stage-12f.md)等用户操作。`verify.trials` 的独立评分、`replay.writes` 的[实际写沿核对](stage-68.md)也要有无 Python 的数据入口。用户自己编写的任意 Python 回调不由编译器执行，独立参考可提供明确的激励、预期值或外部验证合同。

### 外部实现、执行与时序

| 入口 | 原生基础 | 待交付或核对的操作 | 阶段 |
| --- | --- | --- | --- |
| [`process`](stage-16-process.md) | `--replay-bundle` 只重放编译或仿真请求 | 为明确授权的外部工具隔离输入、记录输出和失败，核验后再交付或重跑。正常退出却有错误日志、旧文件、超时、信号终止与真实失配分开处理 | 129 |
| [`mapping`](../xdl_tools/mapping/) | 通用网表、来源与声明资源 | 显式目标驱动 Yosys/ABC，核对存储、乘法、逻辑和引脚映射，验证所用文件及报告。不能把直接门图的寄存器展开计作硬 RAM | 132、135 |
| [`extensions`](../xdl_tools/extensions/__main__.py) | `--extension`、`--emit extension-lock`、`--extension-lock` | 对照清单与闭包锁互认；将显式任务调用迁到无 Python 的扩展合同，任务执行前后核对输入，拒绝任务缺失或越权 | 133、135 |
| [`bind`](../xdl_tools/bind/) | `--device`、`--select`、`--emit binding` 和绑定后双 RTL | 交付选定实现、引脚来源、独立模型输入和可选 Icarus 回放。`--device --sim` 执行的是 XDL 行为，不是厂商模型 | 133 |
| [`rtl_ip`](stage-120.md) | 逻辑签名和模型可直接运行 | 读取受信外部 Verilog/SV，按实例接入，验证特化、符号、方向、延迟及绑定后的实际文件。用 Yosys、Icarus 对照综合前后；缺行为模型不得声称内置仿真通过 | 133 |
| [`replay`](../xdl_tools/replay/) | 逻辑仿真及带预期的轨迹 | 向实际映射网表和模型重放事件，核对引脚、写入落地和首差。Yosys、Icarus、vvp 版本、模型及替换配置可追溯 | 134、135 |
| [`timing`](../xdl_tools/timing/) | `--timing` 与 `--emit timing` 产生逻辑检查结果 | 直接导出并回读约束，按显式 Liberty 和目标调用综合与 OpenSTA。核对单位、角、路径覆盖与负裕量，不能把 L0 当签核 | 135 |
| [`clockpaths`](../xdl_tools/clockpaths/) | 时钟域、同步结构及约束 | 按声明的关系核对映射后的跨域端点、路径与例外，使用 Yosys、OpenSTA；查仅一端覆盖、漏同步级和过期报告 | 135 |
| [`coverage`](../xdl_tools/coverage/) | 逻辑图、来源和定时对象 | 对照目标合同核验模型、布线网表与时序覆盖，必要时显式调用 Icarus 与 Yosys 展开。区分缺模型、黑盒、无路径及未测；不是功能覆盖率 | 135 |

## 不能只替换命令分发器

在 `cf147b92` 的 [extensions/](../extensions/) 下有 9 份包清单。7 份声明了 `[tools]`，按清单版本合计 18 个入口，按包名与任务名去重为 12 个。另两份 [ice40.register](../extensions/ice40/register/package.toml) 和 [xilinx.xc7](../extensions/xilinx/xc7/package.toml) 只有数据绑定，不计入脚本任务。

| 包与任务 | 必须复测的结果 |
| --- | --- |
| [ice40.io](../extensions/ice40/io/package.toml) `replay` | Icarus 两种语言模式、实际模型、引脚冷启动与首差。兼容名 `iceio` 对应此入口 |
| [ice40.product](../extensions/ice40/product/package.toml) `map / external / place / build` | 分别核对 XDL 与外部乘法映射、nextpnr 布线及路径。兼容名 `iceproduct` 指向布线。构建定制 nextpnr 属工具准备，须提供可直接指定的成品工具路径，不能要求用户先跑 Python |
| [ice40.ram](../extensions/ice40/ram/package.toml) `map / inspect / timing` | 复核真实 RAM 数、初始化位、实际写沿和时序弧，区分寄存器与硬块 |
| [ihp.sg13g2 1.2.0](../extensions/ihp/sg13g2/package.toml)、[1.3.0](../extensions/ihp/sg13g2_v13/package.toml)、[1.3.1](../extensions/ihp/sg13g2_v131/package.toml) `timing / clockpaths / dual` | 分别回放单钟、跨域关系和双钟预算。保留工具、Liberty、约束、端点及版本差异，不跨版本复用结论 |
| [lab.pll](../extensions/lab/pll/package.toml) `verify` | 独立模型仿真和 OpenSTA 派生时钟对象回读分别验收，不能把实验模型当器件认证 |

旧 [Rust 读取器](../src/extensions/registry.rs)和 [Python 读取器](../xdl_tools/extensions/__init__.py)均要求任务引用 `.py` 文件。[扩展宿主](../xdl_tools/extensions/__main__.py)用当前 Python 执行包脚本，[进程管理](../xdl_tools/process/__init__.py)还会启动 Python 监督进程。第 133 阶段须同时解决任务描述、执行器和锁版本，第 135 阶段逐包核对实际输出。保留旧清单与锁的读取和篡改检查，不把加载旧包等同于执行过任务。新入口只能按明确的操作和输入执行受信外部工具；不得让通用核心按厂商分支、执行包内任意脚本，或将旧锁静默升级。

## 验收与发布

1. **按用户输入验收。** 只挂载实际 `xdl`、用户原始输入和明确的依赖，清空环境，不挂载 Python、`xdl_tools`、源码仓库、隐式缓存或旧工具生成的必需中间文件。外部工具只在所选操作需要时单列，核对其启动链不依赖 Python。规定离线模式的功能断网执行。
2. **同时核对成功和失败。** 对比输出内容、路径、JSON 字段、错误码、首差位置、改动传播、恢复与外部副作用。锁不符、缺工具或超时按实际原因返回，不允许悄然调用旧入口。删去旧路径前确认历史输入仍能按原有合同使用。
3. **区分产品与验收器。** [Rust 集成测试](../tests/)、[隔离回放](../experiments/iteration/standalone.py)、四语言基准、独立预期和[历史包构建](../experiments/stage103/delivery/)是开发或发行端工具。宿主可以用 Python 驱动，但发布物和用户操作不能依赖它。若一种能力目前只出现在实验脚本中，例如综合差异，须提供原生入口后才能计入用户能力。
4. **第 136 阶段按交付物复核。** 从[候选包](release-checklist.md)解包，逐项记录命令、输入、实际程序、所需外部工具、结果及复测位置。以同一个程序完成编译、验证、工具操作与编辑服务；仅检查 `--help`、二进制依赖、输出文件存在或历史归档，都不能结案。

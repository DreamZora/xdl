# 第 103 阶段　静态候选包与升级复核

**Linux x86-64 本地候选 `7348fd8b` 通过双重建、隔离安装及[旧工程迁移](stage-103-delivery-upgrade.md)。** 程序仍显示 `xdl 1.0.1`，与原私有发行版仅凭版本号无法区分。按[签收记录](measurements/stage-103/delivery/receipt.json)的修订及归档摘要核对，静态程序摘要前缀为 `d8d887c7f4fb`。原私有版使用三个旧名组件，候选使用[五个库键、十三个公开组件](../stdlib/README.md)。升级时可保留原库根和调用方先换程序，再成套迁移库、调用者与锁。

## 解包后能做什么

[上手命令](../experiments/stage103/delivery/START.md)在包内为 `README.md`。两组独立构建各将归档解到全新目录，在 `/kit` 和 `/独立 工程` 各执行 81 条命令。其中 15 条验证预期拒绝。每个命名空间只读挂入安装副本，无仓库、网络、Python、LLVM 或主机工具。普通程序与 ORC 的测试另计。

| 标准库工程 | 激励 | 每条硬件路径的观测 | 检查重点 |
| --- | ---: | ---: | --- |
| [LimitStage](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage103/delivery/examples/std/LimitStage.xdl) | 10 拍 | 19 | 补码饱和、标志与数据同时交付、复位 |
| [Blend](https://github.com/DreamZora/xumi/blob/7a07f2812965bc58dafd55f5fd2fb093f66c3069013007f7c0fee273199c9693/examples/std/Blend.xdl) | 6 拍 | 11 | 舍入、掩码合并、暂停与气泡 |
| [conveyor](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage93/flow/edit/usinglib/first.xdl) | 20 拍 | 39 | 旁路、切断反压、双队列占用、复位后首项 |
| [Field](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage95/range/Field.xdl) | 7 组 | 7 | 有效的零、最后合法偏移和部分越界 |
| [readout](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage103/delivery/examples/std/readout.xdl) | 4 组 | 4 | 三选一的低位顺序、独热码、两处有效位 |

每个工程从隔离环境捕获双 RTL、字级和门级 RTLIL，并验证签名、实际依赖、映射与 V1 两次请求。复用仿真计划后，轨迹和网表映射与命令行相同。时序题跳过首次复位前的观察，之后沿前沿后分别查全部输出。四种原始输出与四种通用综合结果各验 80 组观测，未把重复安装计作额外向量。回放用宿主机 Icarus 和 Yosys，原始 RTLIL 先转成 Verilog。两种 RTL 各自独立解析再加入测试台。参见[隔离与回放](../experiments/stage103/delivery/isolate.py)。

另测用户库缺失、重排、改坏和恢复，扩展包锁及逻辑与物理绑定。扩展演示中的物理验证状态为 `not_run`。原私有版的 20 组参数在旧版、只换编译器、成套升级、回退四个状态下各核对 178 个样本。八次错锁都在写入前拒绝。两版相同的 9 位误接均在调用点第 13 行第 72 列报 `E_TYPE`。

## 交付范围与错版拒绝

两份工程归档各 57 个文件，两份材料归档各 211 个文件；同类归档逐字节一致。Rust 1.99.0 静态 PIE 使用 Fat LTO、O2 和压缩相对重定位。工程包不带试用根。[权利声明](licensing/private-1.0.md)沿用私有范围。材料包包含项目源码、锁、目标构建的 37 个第三方依赖记录、101 份声明文件、glibc 源材料、实际链接输入与脚本。默认重链接和重定向五个同版系统库输入都得到同一程序，各跑 5 拍 Blink。改坏捕获对象后在链接前拒绝。

[首次联合重建](../experiments/stage103/delivery/materials.py)在 Python 3.14 的 forkserver 子进程找不到 `__main__.build_once`，尚未调用 Cargo。验收脚本修订 `2442851a` 将工作函数移到可导入的模块，随后完整重建成功。两次使用同一候选输入。构建时应使用含这次修复和签收记录的主分支执行脚本，传入候选修订。

[F45](language-feedback.md#f45-试用包验收器误拒当前默认特性)核对五项默认特性，实跑原生类型与双域同步复位预算。改写包内摘要后的九种错版逐一拒绝，包括混入试用文件、删掉时序预算、换成旧程序、错列特性和改成正式发行通道。[F50](language-feedback.md#f50-候选验收矩阵的漏项)另对[真实签收记录](../experiments/stage103/delivery/test_receipt.py)删改六项，删掉一次门级输出并重新统计行数仍拒绝。历史 RC1 矩阵和原私有版重链接按原入口复核。

## 如何复核

从仓库根执行，需要包含候选修订的 Git 历史。把 `old` 设成保存了[原版两个归档](1.0.1.md#归档核验与试跑)的目录。构建程序只读这两个归档，用[原版签收记录](../experiments/release_bom/receipt-1.0.1.json)核对后解到临时目录，复用其中固定版本的 glibc 源材料。选择全新的输出目录。

```sh
set -eu
proof=docs/measurements/stage-103/delivery/receipt.json
rev=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["revision"])' "$proof")
out=$(mktemp -d)/dist
python3 -m experiments.stage103.delivery build "$rev" "$old" "$out"
python3 -m experiments.stage103.delivery verify "$out"
cmp "$proof" "$out/receipt.json"
(cd "$out/kit" && ./xdl examples/std/conveyor.xdl --library-root stdlib --sim examples/std/conveyor.jsonl)
```

`verify` 只读两个候选归档与受信仓库，核对签收摘要、源码、特性、依赖、权利范围文件和真实链接输入，不执行归档中的程序。重建需 Linux x86-64、Python 3.14、Rust 1.99.0、离线 Cargo 缓存、静态链接环境、GCC、LLD、readelf、bubblewrap、Icarus 与 Yosys。参考[原版环境](../experiments/patchkit/BUILD.md)和[重链接方法](../experiments/release_bom/VERIFY.md)。随包声明、命令和程序只覆盖本地候选。原版工具的受信清单仍只认原版。

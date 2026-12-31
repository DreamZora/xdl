# 45c　现代 HDL 能力基线与 Xumi 缺口

**优先解决三类仍需手工维护的关系。** 一份静态描述能否稳定生成一组电路，一组连接能否保留字段、方向与时钟身份，一条数值表达式能否看出宽度、符号和边界行为。能用现有语言稳定表达、核对的算法和结构先进入库。通用检查、生成与调试先由工具承担。是否引入新语言机制要用显式写法作对照。

## 可核对的外部能力

2026-12-27 复查[相近项目](related-projects.md)和[专题研究](studies/README.md)的上游文档、发布记录与回归用例。独立 RTL 语言选 Veryl、Spade、Arch。DSLX 仅用于数值与验证语义对照，不把 XLS 自动排程当作显式 RTL 时序。下表记录能找到公开接口或测试的能力，没有运行外部编译器或比较速度。Veryl 与 Spade 的在线手册可能跟随开发分支变化。版本对照见 [Veryl v0.23.0](https://github.com/veryl-lang/veryl/releases/tag/v0.23.0) 和 [Arch v0.74.2](https://github.com/arch-hdl-lang/arch-com/releases/tag/v0.74.2)。

| 能力 | 实际提供的机制 | 适用于 Xumi 的判据 |
| --- | --- | --- |
| 参数和静态生成 | Veryl 的 [generate](https://doc.veryl-lang.org/book/05_language_reference/06_declaration/09_generate.html) 用具名范围和条件生成声明。Spade 用 [gen if](https://docs.spade-lang.org/metaprogramming.html) 只展开选中的分支，可以配合递归处理数组。Arch 的 [where 回归](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/tests/param_where_constraints.rs) 对照默认值、调用实参和单独编译 | 区分展开条件和硬件选择。给每个展开对象保留源位置、索引、参数和调用实例。失败在错误调用点复现 |
| 数据与端口 | Spade 分别描述[结构体](https://docs.spade-lang.org/types.html)、[枚举和模式匹配](https://docs.spade-lang.org/enums.html)及[逆向信号](https://docs.spade-lang.org/wires.html)。Veryl 的 [interface 和 modport](https://doc.veryl-lang.org/book/05_language_reference/08_interface.html) 按角色定义成组端口 | 分开定义数值的位布局和连线的方向。既查字段宽度，也查方向、端点归属和扁平化后的实际网 |
| 数值 | [DSLX 位运算与移位](https://google.github.io/xls/dslx_reference/#shift-expressions)允许无符号移位量与左操作数不同宽，右移填充由左操作数的符号性决定。[算术结果](https://google.github.io/xls/dslx_reference/#binary-expressions)与操作数同型，要保留额外位时显式扩宽 | 保留 Xumi 回绕和扩位的区分。独立约定超宽移位、符号扩展及乘法结果的宽度，避免把某个工程的截位策略设为默认 |
| 复用 | Veryl [泛型](https://doc.veryl-lang.org/book/05_language_reference/14_generics.html)覆盖函数、模块和接口。[标准库](https://doc.veryl-lang.org/book/05_language_reference/16_standard_library.html)有专属名字空间。Spade 的 [Swim 依赖](https://docs.spade-lang.org/libraries.html)支持本地路径及固定 Git 修订 | 先查普通 Xumi 模块是否足够。相同特化可共享定义，独立状态和依赖身份不能合并。标准库和自定义库应通过同一套规则使用 |
| 时序与有效性 | Spade 的[流水线](https://docs.spade-lang.org/pipelines_hw.html)能诊断值尚需几级才可用。Veryl 有[时钟域标注](https://doc.veryl-lang.org/book/05_language_reference/15_clock_domain_annotation.html)。Arch 公开了[时钟和复位域检查及历史互相遮蔽的反例](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/doc/cdc-rdc-evidence.md) | 延迟、启动间隔、受阻时的保持和真正交付需要分别观察。复位域豁免不能同时屏蔽跨时钟错误。域检查不能给出器件裕量 |
| 验证与调试 | Veryl 的[集成测试](https://doc.veryl-lang.org/book/05_language_reference/13_integrated_test.html)区分本机、SV 和 cocotb。Spade 的[测试](https://docs.spade-lang.org/simulation.html)能结合 cocotb 和波形。Arch 的[使用说明](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/README.md)列出自动断言。[DSLX QuickCheck](https://google.github.io/xls/dslx_reference/#quickcheck)可从属性生成输入 | 对照触发次数、采样相位、反例、可达性和实际引擎。明确区分随机测试、有限帧证明与不受帧数限制的证明 |
| 编辑和互操作 | Veryl 提供[语言服务器](https://doc.veryl-lang.org/book/06_development_environment/08_language_server.html)并支持[引用外部 SV 名字](https://doc.veryl-lang.org/book/05_language_reference/10_systemverilog_interoperation.html)。后者的可解析性取决于下游实现 | 编辑器和批处理必须解析到同一符号和源码区间。外部 IP 要核对参数、引脚、可执行模型与任务类型。保留无法核实的配置 |

## 15 个可执行的语法探针

冻结 [Rust 前端](../src/syntax/parser.rs)与[表达式检查器](../src/elab/expr.rs)在 `abea642` 的状态。在这个修订中，`local-types` 已进入 [Cargo 默认特性](../Cargo.toml)，旧入口 `--no-default-features` 保留。这里只说明编译器行为，采纳依据另查 [45a](stage-45a.md)、[独立修改](stage-45ai.md)和[保留工程](../experiments/stage45hold/README.md)。

在 Linux x86-64、Rust 1.99、Python 3.14 上分别重建，两套程序的 SHA-256 前缀为 `947184e7` 和 `bee3e368`。两侧各 15 项符合预期，旧构建 3 个合法、12 个拒绝，默认 4 个合法、11 个拒绝。唯一预期差异是局部标注。旧版拒绝被正确复现不等于相应特性可用。下方只验语法、展开和 IR 导出，硬件行为要靠后面的工程验证。

从完整 Git 仓库根运行。使用历史源码独立目录，保留现有构建。修改语言后，先保存原拒绝，再把新的肯定用例和原错误案例分开登记，不把任意非零退出计作通过。

```sh
set -eu
mkdir -p target
w=$(mktemp -d "$PWD/target/features45.XXXXXXXX")
git archive abea642 Cargo.toml Cargo.lock build.rs src examples stdlib | tar -x -C "$w"
cargo build -j 2 --locked --release --bin xdl --manifest-path "$w/Cargo.toml" --no-default-features
cp "$w/target/release/xdl" "$w/base"
cargo build -j 2 --locked --release --bin xdl --manifest-path "$w/Cargo.toml"
cp "$w/target/release/xdl" "$w/local"
python3 - "$w/base" "$w/local" <<'PY'
import json, re, subprocess, sys, tempfile
from pathlib import Path
cases = {
    "x +% 1": "ok",
    "(bit_at(n, 0) ? 1 : 0) ? x : 0": "ok",
    "slice(cat(x, n), 7, 0)": "ok",
    "slice(x, 8, 1)": "E_RANGE",
    "x +& x": "E_TYPE",
    "x * x": "E_CONST",
    "x >> n": "E_SYNTAX",
    "bit_at(x, n) ? x : 0": "E_CONST",
    "f(x)": "E_CALL",
    "x +% 256": "E_RANGE",
}
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)/"P.xdl"
    for program, typed in zip(sys.argv[1:], ("E_SYNTAX", "ok"), strict=True):
        inputs = "module P[W: pos = 8](in x:uint[W], in n:uint[3], out y:uint[W])"
        def check(body, want, head=inputs):
            path.write_text(head+" { "+body+" }\n")
            result = subprocess.run([program, path, "--emit", "ir"], text=True, capture_output=True)
            if not result.returncode:
                json.loads(result.stdout)
                got = "ok"
            else:
                got = re.search(r"\bE_[A-Z_]+\b", result.stderr)[0]
            if (result.returncode, got) != (int(want != "ok"), want):
                raise SystemExit((program, body, want, result.stderr))
        for expr, want in cases.items():
            check("drive y = "+expr, want)
        check("let a:uint[W] = x drive y = a", typed)
        check("drive y = x", "E_SYNTAX", inputs.replace("uint[W]", "sint[W]"))
        check("drive y = x", "E_SYNTAX", inputs.replace("uint[W]", "Pair"))
        check("for i in 0..W { drive y = x }", "E_SYNTAX")
        check("drive y = x", "E_CONSTRAINT", inputs+" where W <= 7")
        print(Path(program).name, "15/15")
PY
```

**三个容易误读的结果。** `x * x` 的 `E_CONST` 表示星号在展开期可以乘自然数，这里却传入硬件信号。不能将乘法工程的成功当作数据通路已有乘法操作。`bit_at(x, n)` 的 `n` 是硬件值，静态取位拒绝它。运行期选一项应另核对无效编码和多路选择器代价。`Pair` 和 `f` 两个探针只测具体写法。没有用户定义类型和函数的判断还要检查该修订的模块、类型、绑定声明和内建调用规则。

## 当前边界与替代写法

按同一修订区分三类事实。**核心**指默认 Rust 构建从 Xumi 源码直接检查或执行。**库**指可读、可替换的普通 Xumi 实现。**工具**包括工程工具和限定实验，调用者仍需安排具体配置。第 46 阶段的链接用于解释该快照已有的试用模块，收录与性能结论以各模块验收为准。

### 类型、展开和复用

| 问题 | 今天可用的办法 | 还缺什么 |
| --- | --- | --- |
| 局部推断和诊断 | 核心区分 `bit` 与 `uint[1]`。带结果类型的 `let` 可以约束两个常量分支。[44a](stage-44a.md) 和 [44b](stage-44b.md) 修了词法、条件和期望类型传递 | 两个未定宽常量的比较不能从一位布尔结果推回操作数宽度。应先给操作数标注，不能为了消掉错误默认补 32 位 |
| 参数与重复结构 | 核心有 `pos` 参数、`where`、常量算术、具名实例和[共享特化](modules.md)。[静态拓扑工具](stage-12e.md)可生成不等长分区和普通实例 | 没有源内条件生成、重复声明、定长数组值或索引实例组。更改拓扑仍需维护生成源、生成文件和坐标的对应关系 |
| 记录、角色与选择 | [字段工具](stage-12d.md)把布局生成为拼接、切片和掩码。[成组接线](stage-21.md)可按角色核对若干实例。核心看到扁平端口与逐线绑定 | 没有用户记录、按角色反向的接口、枚举和穷尽匹配。端口名、宽度都合法也可能整组接错。字段身份、位序、端点意图要分别留证 |
| 符号与乘法 | 核心有无符号比较、`+%`、`-%`、`+&` 和定界取位。[std.math](../experiments/stdlib/std/math.xum)提供符号序、幅值、进位和借位。[Mul8](../examples/mac/Mul8.xum)显式构造补码乘积 | 没有原生有符号数、硬件乘号或自动符号扩展。跨宽度、混合符号及最小负数取幅值都要由调用者说明。饱和、舍入和截位仍由库或工程选择 |
| 静态和运行期移位 | [XShiftBy](../experiments/stdlib/std/XShiftBy.xum)支持固定距离 `1..W`，零位可直连。[XShift](../experiments/stdlib/std/XShift.xum)支持 `W ≤ 64`，距离宽 `bits(W)`，左补零，右按选择补零或符号，距离达到字宽时全部填充 | 没有通用移位运算符。不能把 [Alu32](../examples/rv32/Alu32.xum) 的低五位掩码移入库的默认语义。未覆盖的宽度、越界选位和移动距离要有明确结果或拒绝 |
| 可组合库 | 核心支持[源码库导出和私有成员](source-libraries.md)、[逻辑导入和别名](logical-libraries.md)、`--library` 绑定。[44c](stage-44c.md)修复同名库与声明顺序的耦合。[清单锁](logical-project.md)和[固定 Git 修订](stage-20e.md)由工程工具处理 | 复用粒度以模块为主。没有可导入纯函数、类型参数或记录方法。先比较参数模块与函数写法，分别测重复逻辑、诊断定位和编辑失效范围 |
| 通用组件 | 现有[普通库](../experiments/stdlib/std/README.md)及[流控与队列](stage-46a.md)、[编码与数据选择](../experiments/stdlib/std/coding.xum)、[计数与控制](stage-46c.md)、[跨域封装](../experiments/stdlib/std/crossing.xum)共用用户库的导入路径 | 组件名不能推出代价。调用者仍需核对缓冲槽数、停顿、非法编码、复位优先级、支持的宽度和域关系。例如 `XResetReady` 不能代替复位同步器 |

### 电路、验证和编辑

| 问题 | 今天可用的办法 | 还缺什么 |
| --- | --- | --- |
| 事件与跨域 | [时钟](clocking.md)区分上升、下降、双沿和电平锁存。双沿同写可用显式事件和行为 RTL，默认综合导出拒绝。[8c](stage-8c.md)检查层次域、事件桥和异步 FIFO | 停钟、同时沿和复位释放都需验证。任意外部网表的跨域可靠性、亚稳态和复位解除时间超出该检查范围 |
| 流水线与交付 | 核心表达寄存器、使能和握手信号。[40b](stage-40b.md)与[41b](stage-41bind.md)用工程配置绑定延迟、旁带和事件预期 | 签名相同的实现可能相差一拍。没有通用调用时序检查。先对齐有效、接受、可见、交付和取消，固定级数无法单独描述反压 |
| 存储与未知 | 核心有[同步 RAM、ROM 和队列](storage.md)，区分同址冲突、部分写和未初始化位。[42a](stage-42four.md)追到特定 Yosys 步骤改变未知读使能的结果 | 已知激励下的未初始化数据与控制输入 X/Z 分开统计。未知位传播不能替代完整四态验证。[42b](stage-42b.md)的目标决策也不能凭资源数推断数字模型可用 |
| 时序、原语与互操作 | 核心合并 [`@period`、`timing` 与 `.xumt`](stage-7b.md)，检查主钟及接口预算。[单钟 STA](stage-15.md)、[双域路径](stage-24.md)和[原语模型](stage-9b.md)分别依赖显式目标与外部工具。核心可输出[双 RTL 和两级 RTLIL](stage-8a.md) | L0 成功仍需查实际端点、例外、目标库和裕量。没有任意 SV 接口导入或通用器件签核。模型缺失、路径未覆盖、容量不足分别记录 |
| 仿真与验证 | [解释器](stage-23.md)与[可选 ORC](stage-7d3.md)按支持范围执行。[验证工具](stage-25.md)已有固定种子试验、有限步二态 SAT 和反例重放 | 显式多钟事件、存储不能套用隐式沿 ORC 的吞吐。没有源内通用属性声明。未触发、有限步无反例、归纳证明和外部环境失败必须分开 |
| 工程与 AI 修改 | [常驻会话](stage-7d2e.md)支持失败恢复和重放。[RTL 来源](stage-rtl-map.md)保留映射。[编辑器](logical-editor.md)检查未保存内容，提供文档符号及[格式化](stage-45fmt.md)。[修改试验](stage-27.md)保留错误轨迹 | 该修订的 [LSP 请求表](../xumi_tools/editor/server.py)尚无跨文件定义跳转、引用和重命名。生成对象的修改需定位到模板和实参。[独立 AI 样本](stage-45ai.md)只能支持已验证任务，不能推定普遍提速或真人效率 |

## 有限验收范围

以下八项是建议的复核顺序。编号只在本页用于说明依赖。**基线已经测到的部分**列在上一节。下表中的新增能力和故障试验要分别交付，不计入 45c 的通过数。关联 [F01～F32](language-feedback.md) 的旧题都只作回归。

| 顺序与归属 | 固定对照 | 能区分成败的检查 |
| --- | --- | --- |
| 1　先守住兼容性，编译器 | 前述 15 项、[同名库交换](stage-44c.md)、[局部类型保留工程](stage-45hold.md) | 原有合法工程行为不变。默认构建只放行有证据的新写法。局部常量 255 通过、256 定位到字面量。只改依赖顺序，比较冷构建、热构建、出错再恢复的绑定及输出 |
| 2　并行核实数值，先库后语言，F07、F16 | [显式算术](../examples/rv32/Alu32.xum)、[FFT](../experiments/fft/README.md) 对照普通库。用独立整数模型计算定宽结果 | 1～5 位穷举符号序、全积和可编码的移动距离。另测 17、32、64、65 位，距离选可编码的 0、1、W−1、W、W+1。最小负数、混合符号、移位量超宽均有明确结果或诊断。65 位超出当前动态库，单列拒绝。比较静态直连与动态桶形移位的综合代价 |
| 3　并行核实静态生成，展开器候选，F03、F09、F12 | [中断汇聚](../experiments/irq_scale/README.md)和[不等长分区](stage-12e.md)分别保留普通 Xumi、生成文件、候选三版 | 规模 1、3、4、17 和末组不满。选中分支只产生所需对象。硬件值作展开上界、非法空宽度、重复驱动和超预算必须定位到模板、坐标及调用点。运行期选路另测非法编码，不能悄悄变成静态取位 |
| 4　沿用 3 的身份规则，先数据布局后接口，F01、F02、F08 | [坐标互换](stage-12d.md)、[查询快照](stage-31.md)、[双队列换位](stage-21.md)。独立维护预期字段位段和端点连接 | 往返打包还要逐位对照预期布局。检查同拍重叠写、漏字段、相反方向、多驱动和跨域。合法却接反的整组连接须由独立意图检查捕获。再试三个有效值占两位的枚举，分开检查缺分支、分支重叠和非法硬件编码 |
| 5　用 2 和 4 的结果复核复用粒度，库和工具 | [普通自定义库](source-libraries.md)与标准库分别调用一份纯组合变换和一份有状态组件。同一依赖用两个别名，替换后再切回 | 相同特化共享定义、不同实例状态隔离、私有名不可见、锁被修改要拒绝。纯函数候选仅允许组合变换，递归、隐式状态及跨域读写需有明确拒绝。若普通模块的修改范围、硬件和诊断已相当，保留模块 |
| 6　与 2～5 并行，时序和器件，F06、F28～F32 | [两拍和三拍交付](stage-40b.md)、[旁带错拍](stage-41bind.md)、[切换镜像](stage-42paths.md) | 加入反压、取消、两域同时沿及分别复位。逐项配对接受与交付，检查序号和错拍。对映射网表换镜像重建，[约束](stage-24.md)故意漏端点、误切同步链、收紧到负裕量。缺模型和未分析分别停在对应步骤 |
| 7　与 6 并行，验证工具，F05、F13、F19 | [有限步证明](stage-25.md)、[显式事件](stage-32.md)、[未知读口](stage-42four.md) | 对等待期间数据保持和复位取消各造正确实现、实际违例和前提未触发三组。输出时钟、相位、触发数、界限和首差轨迹。反例回到相同修订可复现。对二态验证另注初值假设，不能消除未知位故障记录 |
| 8　随各项交付，工程和 AI，F04、F14、F18 | [未保存的多文件编辑](logical-editor.md)、[格式化](stage-45fmt.md)、[双故障定位](stage-27.md) | 依次换别名、改被导出成员、移动目录、制造重名再撤回。定义和引用须落到正确库及文件区间。安全重命名遇遮蔽、旧版本或锁冲突要原子拒绝。选区排版应幂等、保留注释和行为。修一处后仍报另一处，修复后空目录重放一致 |

**完成条件按机制逐项判断。** 每行保留实际命令、输入摘要、旧写法、失败样本、支持范围及首个未覆盖项。新语义先在[反馈清单](language-feedback.md)记录无法由普通工具或库解决的共性故障，再按[四轮验证](circuit-validation.md#四轮验证与收录条件)登记最小正反例、至少两个不同领域、候选冻结前封存的新工程、独立 AI 配对修改。公开题、自动重放和编译成功均不能替代后两轮。真人评审按[当前计划](roadmap.md)暂不纳入。

涉及硬件的改动，用同一独立期望对照解释器、支持范围内的 ORC、双 RTL 与两级 RTLIL 综合前后。按同一目标、约束和工具版本比较状态、单元和实际路径。编译冷启动、编辑到首个正确结果、仿真吞吐、独立修改的尝试次数分列。等价写法如引入额外状态、改变交付时刻或漏掉原本能报的错误，停止默认迁移。保留库实现或工具实现可以解决对应问题，语言特性仍按实际支持情况单列。

## 在同一快照复测工程入口

接上面的 `w` 运行。首次仅增加 `tests` 时漏了局部类型和条件测试使用的外部夹具，Rust 编译阶段即停止。补齐下面两个来源后，默认构建的 9 组共 55 项通过，无忽略。随后用独立生成的 release 默认程序分别回放[标准库调用](../examples/std/MaskedPick.xum)和[自定义库调用](../examples/imports/AudioMeter.xum)，解释器核对 4/4 和 10/10 个样本。这一组只复查工程入口、条件、绑定、通道、层次及映射，不包含上述候选的新增验收。

```sh
git archive abea642 tests experiments/round3/scaling/Strip.xdl experiments/stage44b | tar -x -C "$w"
(
    cd "$w"
    cargo test -j 2 --locked --test syntax_regressions --test elab_regressions \
        --test logical_libraries --test local_types --test channel_front --test channel_sim \
        --test multiclock_hierarchy --test storage_maps --test map_cli
    ./local examples/std/MaskedPick.xdl --library std.bits=stdlib/std/bits.xdl \
        --sim examples/std/MaskedPick.jsonl
    ./local examples/imports/AudioMeter.xdl --sim examples/imports/AudioMeter.jsonl
)
```

# 第五阶段验收单 · 从 Xumi 源文件到 Rust 生成的双格式 RTL

**第五阶段已完成，2026-12-24。** [构建与实测结果](#第五阶段结果)见下文。 目标是让用户拿到一个独立可执行文件，改参数、查错误、导出两种可读 RTL，能用现有电路和独立工具验证结果。以 `ec98dc97bd38` 的源码和参考向量为起点。以下清单同时用于 Python 对照和 Rust 验收。

## 先限定要支持的输入

以[配置清单](stage-5-cases.csv)为准，空参数格表示不传该参数，走源文件默认值。每种格式独立完成 **15 组、1,116 个向量**。其中 14 组来自 [next 共同回归](../experiments/syntax/suite.py)，另加一组跨越机器字长的加法。禁止按文件名、模块名或参数表特判。另做改名、重排独立方程和新增参数值测试。

| 源例 | 参数范围 | 每种格式 | 必须观察到的行为 |
| --- | --- | ---: | --- |
| [Adder](../examples/adder/next.xum) | W = 8（默认）、1、2、65 | 4 组 / 162 | 扩位加、回绕、切片和进位。65 位操作数各取 0、1、2⁶⁴−1、2⁶⁴、2⁶⁵−1，枚举 cin，以整数和核对全部 66 位 |
| [Blink](../examples/blink/next.xum) | 半周期 N = 1、2、3、5、8、9、25,000,000、2³²+3 | 8 组 / 378 | 精确分频、最小计数宽度、同沿读旧值、同步复位优先于翻转。`tick` 是使能 |
| [Fifo2](../examples/fifo2/next.xum) | W = 8（默认）、1、17 | 3 组 / 576 | 满时同拍出入、背压期间保持、复位清空。首次复位后核对沿前实际交付和沿后新队首 |

Blink 前六组跑完整短轨迹，两个长周期配置各只有 34 个启动向量。另用[边界测试台](../experiments/syntax/verify_rtl.py)在两种 RTL 中只预置 `count = N - 2`，检查两次翻转、临界复位与计数宽度。单列结果，避免把跳过的周期算为已仿真。

**时钟检查另计。** [LevelBridge](../examples/clocks/level.xum) 原例须通过前端检查，保留源上升沿、目的下降沿、域归属和复位方式。把 `drive seen_out = sampled` 改为 `drive seen_out = held` 须在引用处报 `E_CDC` 并指出两个域。只报语法错误或不支持不能通过此项。这里仅验前端，完整多时钟事件重放留到下一阶段。

## 建议的提交顺序

| 次序 | 每次提交可独立复查的成果 | 完成信号 |
| --- | --- | --- |
| 5.1 | 先写接受外部编译器路径的验收程序，冻结上表接口、输入和预期。显式参考模式跑 Python | 能复现下表首错。换成空输出、旧产物、打印成功后异常退出的假编译器，或删掉一组用例，均判失败 |
| 5.2 | Rust 工程、锁文件、命令行、源位置、参数、类型化硬件图和首个 SV 输出器 | Adder 四组通过，改名后仍可用。W=0 精确定位。普通用户运行编译器无需 Python、Scala 或 LLVM |
| 5.3 | 加入状态、时钟、复位、位宽推导和同步更新 | Blink 八组及长周期边界通过。检查图中保留时钟引用、触发沿、复位极性与优先级 |
| 5.4 | 并发方程与域检查分两次提交 | Fifo2 三组通过。LevelBridge 正反例通过。对象身份、端口方向和位、原语端口角色、源范围可独立查询 |
| 5.5 | 加 Verilog-2001 输出、源码追踪回归和发布检查 | 两种格式全量复查。保存版本、命令、逐项结果和首次性能基线，干净环境复跑 |

5.3 起就验证[时序表示第一步](architecture.md#时序与器件扩展路线)。内部用精确数值和量纲表达时间与频率，检验 50 MHz ↔ 20 ns、0.5 ns = 500 ps、错误量纲和非正周期。用图级测试把约束绑定到对象，移动行号后仍指向同一对象。此时不要求解析完整约束语法、加载厂商库或运行 STA。

## 验收程序的可信边界

- 首个平台为 Linux x86-64。用锁定依赖构建 release，记录修订、工具版本、实际二进制绝对路径和摘要。候选模式直接调用该文件，沿用 `xumi <源文件> -P 名称=值 --emit sv|v|ir -o <产物>` 的参数形式。缺少候选即失败。现有 [check.py](../experiments/syntax/check.py) 自行编译 Python 源例，直接跑它只能证明参考版。
- 每个任务使用空目录。参考端可用 Python 生成端口表、向量和测试台。被测文件只取本次候选输出，禁止回退、二次生成或从候选输出反推期望。先用 `iverilog -g2001 -tnull` 或 `-g2012 -tnull` 单读对应设计，再加载测试台，经 `vvp` 核对退出码、完成标记及全部样本。Yosys 按格式读入，执行 `synth -top <顶层> -noabc; check -assert`，记录单元和触发器数。
- 两种格式默认保留 Xumi 文件和行列。插入两行注释后定位随行移动，名称和逻辑不变。关闭源码注释再查行为与结构。实现细节见[可读性规则](rtl-readability.md)。
- 独立核对预期和实际的源例、参数、格式、向量数。缺失、重复、超时、工具错误、不支持、未证明及行为差异分开报告。必测项全部通过才能结束。干净环境只给候选二进制和源文件即可导出，另列实际动态库依赖。外部验证环境单独记录。

## 用错误验证测试本身

固定原始期望，只在临时副本做一次编辑。Python 与两份 Rust 可执行文件分别生成设计，用 Icarus 12.0 重放，两种格式的首错一致。序号从 1 开始，改错后的电路仍须编译成功，由行为比较捕获错误。

| 输入 | 唯一编辑 | 预期首个失配 |
| --- | --- | --- |
| Adder，W=65 | `a +& b` → `(a +% b) +& 0` | 第 19 项，`carry` 实际 0，期望 1 |
| Blink，CLK_HZ=18，BLINK_HZ=3 | 仅在 `let tick` 中把 `HALF - 1` 改成 `HALF - 2` | 第 5 项，`led` 实际 1，期望 0 |
| Fifo2，默认 | `!full \| ready_out` → `!full` | 第 7 项沿前，`ready_in` 实际 0，期望 1 |

另测编译失败。Adder 传 W=0 报 `E_PARAM`，Blink 传 CLK_HZ=13、BLINK_HZ=2 报 `E_DIV`，删去整行 `next count = …` 报 `E_MISSING`。核对错误码、源区间、参数和相关对象，退出非零且无可误用的新产物。

## 独立复查清单

从仓库根目录运行。此段仅核对清单和向量来源。外部验收另见下方命令。

```sh
python3 - <<'PY'
import csv
from pathlib import Path
from experiments.syntax.suite import cases
from experiments.syntax.measure_backends import vectors

def key(name, params):
    return f"examples/{name}/next.xum", name.capitalize(), tuple(sorted(params.items()))

expected = {key(n, p): len(v) for n, p, v in cases(("next",))
            if n in ("adder", "blink", "fifo2")}
expected[key("adder", {"W": 65})] = len(vectors("Adder"))
with open("docs/stage-5-cases.csv", newline="") as f:
    rows = list(csv.DictReader(f))
actual = {(r["source"], r["top"], tuple(sorted((k, int(r[k]))
           for k in ("CLK_HZ", "BLINK_HZ", "W") if r[k]))): int(r["vectors"]) for r in rows}
assert len(rows) == len(actual) == 15 and actual == expected
assert sum(actual.values()) == 1116
print("15 configurations, 1116 vectors per format")
PY
```

## 5.1 外部验收

在根目录执行，需要 Python 3.10+、Git、Icarus 和 Yosys。完整运行包括 30 次清单验证、每种格式各三个额外编辑、三次源码追踪对照、三次故障注入，加上四项前端诊断与域检查，共 52 项。启动向量和计数器预置的结果分别记录在每个长周期配置中。

```sh
python3 -m unittest discover -s experiments/stage5 -t .
python3 -m experiments.stage5 --reference --json /tmp/xumi-python.json
python3 -m experiments.stage5 --compiler ./target/release/xumi --json /tmp/xumi-rust.json
```

可用 `--only Adder --target sv` 等选项检查单个交付点，报告标为部分验收。外部程序只负责生成待测产物。[执行器](../experiments/stage5/runner.py)在空目录里传入独立源码副本，候选模式用空 PATH 运行。[参考端](../experiments/stage5/oracle.py)锁定向量内容和顺序，独立定义接口并核对综合后端口。若要有意更新预期，先审查向量差异再更新摘要。首轮 Python 参考运行 52 项均符合预期。

## 第五阶段结果

**编译器修订 `a3d826dbbe8f`，版本 0.1.0。** 在 Linux x86-64、Rust 与 Cargo 1.93.1、Python 3.14.4、Icarus 12.0、Yosys 0.52 上验证。Rust 的普通 release、静态 release 和 Python 对照各完成 [52 项检查](measurements/stage-5-acceptance.csv)。三者的行为、首错、结构计数和定位检查结果一致。完整 JSON 报告另含运行命令、工作区修订、编译器绝对路径、二进制及设计摘要。命令从仓库根目录执行。

```sh
cargo fmt --check
cargo test --locked
cargo clippy --locked --all-targets -- -D warnings
cargo build --release --locked
RUSTFLAGS="-C target-feature=+crt-static" cargo build --release --locked --target x86_64-unknown-linux-gnu
bin=target/x86_64-unknown-linux-gnu/release/xumi
env -i "$bin" examples/blink/next.xum --emit v -o target/blink.v
python3 -m experiments.stage5 --compiler "$bin" --json target/static.json
python3 -m experiments.stage5.check_extra --compiler "$bin"
```

- 默认 release 为 1,019,992 字节。本机 ELF 依赖 `libgcc_s.so.1`、`libm.so.6`、`libc.so.6`、`ld-linux-x86-64.so.2`。SHA-256 为 `eec8bea0b5b1ae7cb4c7250b5d533d4e2c07af6e4c0b425a8bbba94104fd2e65`。
- 静态 PIE 为 2,130,744 字节。用 `readelf -d` 和 `readelf -l` 确认无 NEEDED 和 INTERP 项。复制到临时目录，只提供二进制和源文件，清空环境变量后成功生成 SV、V 和跨域 IR。SHA-256 为 `50b839ce9815c64b7b24657e1a38797ef7d16c336092a9781f1175372445e7bb`。以上大小与摘要对应本次未剥离符号的文件。
- Rust 22 项测试和验收程序 15 项测试通过。Fifo2 四条更新方程全部 24 种排列生成相同的无注释 SV，各赋值能追溯到编辑后的行号。额外反例把 Blink 的同步复位改成异步，在半周期为 3 时，沿后结果仍符合预期，沿前检查在第 23 拍发现错误。
- [扩展 RTL 检查](../experiments/stage5/check_extra.py)在静态版重放全部 14 个 `next` 电路。两种格式各通过 36 组、3,746 个向量和 190 个嵌套位宽样本，均经过独立语言解析与综合。这里沿用 Python 参考接口与激励，设计文件由 Rust 生成。该清单与 15 组首版清单有重合，分别计数。
- [图导出](../src/dump.rs)按模块、实参、对象名与位范围追踪对象，给出端口方向、角色、声明位置、域和复位优先级。[时序类型](../src/timing.rs)使用精确有理数绑定标量输入主钟，已验证量纲、换算、源码移动与特化切换。第五阶段只检查硬件关系。`@period`、`timing` 和 `.xumt` 的主钟解析见 [6c](stage-6c.md)。
- 第五阶段交付时限单模块，硬件运算覆盖 `bit` 和无符号 `uint`。表达式嵌套和树高限制为 96 层，超出报 `E_LIMIT`。RTL 路径支持组合电路和单域、单沿、同步复位。含多个域、异步断言同步释放或 `sync_level` 时可查看 IR，导出 RTL 报 `E_TARGET`。第五阶段未实现双沿、无复位、锁存、实例、RAM、网表和内置仿真。后续 [6a](stage-6a.md) 交付单域二态解释器，[6b](stage-6b.md) 增加多域事件仿真与双格式 RTL。

### 首次编译性能基线

在 Ryzen 9 7945HX 上绑定逻辑 CPU 13，种子 42，每轮打乱任务及同组两种工具的执行顺序。用[测量程序](../experiments/stage5/measure.py)对每一配置、格式交错启动 7 对新进程，共 [210 对样本](measurements/stage-5-cli.csv)。`manifest_row` 是配置 CSV 的文件行号，表头为第 1 行。表内为各组逐次耗时的中位数，单位为毫秒。

```sh
taskset -c 13 python3 -m experiments.stage5.measure \
  --compiler target/x86_64-unknown-linux-gnu/release/xumi --csv target/stage-5-cli.csv
```

| 输入 | SV 样本对数 | SV Python | SV Rust 静态 | V 样本对数 | V Python | V Rust 静态 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Adder | 28 | 81.000 | 2.245 | 28 | 78.474 | 2.479 |
| Blink | 56 | 78.117 | 2.469 | 56 | 77.527 | 2.410 |
| Fifo2 | 21 | 77.805 | 2.455 | 21 | 73.111 | 2.519 |
| 全部 | 105 | 78.457 | 2.414 | 105 | 77.454 | 2.454 |

计时从父进程启动命令到子进程写完 RTL 并退出，包括启动、读取源码、展开、检查与导出。不清操作系统页缓存。每组首份产物在计时外经过 Icarus 和 Yosys，后续产物要求逐字节相同。这个比较只覆盖三种小电路的命令行导出，包含 Python 启动和导入成本。仿真、综合、增量构建、模型等待和硬件质量需分别评价。

# 60　用独立预期检查映射后的网表

**工程可以在交付前要求数字回放，也能独立复查已有映射。** [通用工具](../xumi_tools/replay/runner.py)直接读取 Yosys JSON，使用工具从这份网表生成的 Verilog 和指定的可信模型。它区分了网表单元、端口、独立数字预期、选定连线和时序。目标任务仍由调用方显式启动，`xumi` 编译和解释不加载外部模拟器。

## 从仓库根试用

先执行 `cargo build --locked --release --bin xumi`。本例需要 Python 3.11+、Yosys 0.52 和 Icarus 12.0。使用[已核对的 iCE40 模型](stage-59.md)，`XUMI_ICE_ROOT` 为安装前缀。仅在可信工程中执行，临时工作目录不提供沙箱。

```sh
work=$(mktemp -d)
pkg=extensions/ice40/product
src=examples/stage59/Product.xum
plan=examples/stage60/product.json
events=examples/stage60/short.jsonl
models="${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40"
target/release/xumi "$src" --events "$events"
target/release/xumi --extension "$pkg" --emit extension-lock -o "$work/lock"
set -- python3 -m xumi_tools extensions --extension "$pkg" --locked "$work/lock" \
  --run ice40.product:external -- "$src" --compiler target/release/xumi \
  --replay "$plan" --vectors "$events" --model-root "$models" --out "$work/map"
"$@" > "$work/first.json"
"$@" --check > "$work/second.json"
cmp "$work/first.json" "$work/second.json"
python3 -m xumi_tools replay "$plan" --netlist "$work/map/mapped.json" \
  --vectors "$events" --model-root "$models"
```

同一份[激励](../examples/stage60/short.jsonl)包含 11 个上升沿，首个低电平用于启动，其余 21 个事件都要符合预期。第 5 拍采入 3 和 7，第 6 拍再次清零端点，第 8 拍仍交付 21。最后四个上升沿看到 21、0、256、65,025。原逻辑先用解释器核对，映射后的独立运行使用[端口与资源约定](../examples/stage60/product.json)。

- `--replay` 与 `--vectors` 同时给[通用映射入口](../xumi_tools/mapping/__main__.py)或使用该入口的包。先检查原有结构要求，再从临时目录中的实际 `mapped.json` 回放。失败不发布新目录，原有目录不覆盖。成功的 `report.json` 关联 `replay.json` 摘要。`--check` 重新综合、回放和比对全部文件。省略回放时沿用 `functional_replay: not_run`。
- 独立 `python3 -m xumi_tools replay` 返回 0 表示所选检查通过，1 表示数字或连线不同，2 表示输入、模型、工具或观测不完整。数字差异数按事件计，首差从 1 开始，保留端口、预期和实际二进制位串。物理引脚另有状态和差异清单。两条入口都保留 `timing: not_run`。
- 两条入口都接受 `--receipt FILE`。可信构建方预先提供 JSON 对象，以 `contract`、`netlist`、`vectors` 为键，值为对应原始字节的 SHA-256。三者须同时匹配。未提供时 `binding` 为 `unchecked`。包锁管理扩展包内容，无法替代工程交付凭据。

## 回放约定

[合同](../xumi_tools/replay/__init__.py)为 `xumi-replay-v1` JSON。严格检查字段、非空单元计数和顶层的全部正向、零起始 input/output 总线，不接受 inout。使用独立的工程预期，不能从待验电路的结果生成参考输出。

| 字段 | 规则 |
| --- | --- |
| `top`、`inputs`、`outputs`、`cells` | 指定顶层、每个端口的位宽和实际单元类型到数量的映射。要求扁平设计，外部单元在原网表中保留接口声明。检查展开模型的全部端口及内部无驱动线 |
| `clocks` | 将每个受测的单比特时钟映到 `rising` 或 `falling`。首行必须是非活动电平。有效沿到来前先稳定非时钟输入，每个声明都要有受检活动沿。纯组合测试显式写空对象。时钟角色由工程指定，不能推断没有申报的事件 |
| `events`、`warmup` | 严格匹配事件总数。前 warmup 行只给 `inputs`，其他行还必须给完整 `expect`。每行同时更新输入电平，等 10 ns 后观察，下一次更新再隔 10 ns。这是零延迟数字模型的测试台时步，不能据此判断最高工作频率 |
| `links` | 如 `[["clk","cells.0.0.RCLK"],["raddr[0]","cells.0.0.RADDR[0]"]]`。按最后一个点拆实例和脚名。整条等宽总线或从最低位起算的指定位置必须直连同一实际线网。拒绝重复或重叠计数、越界和未知端点。空数组表示未查，不能核对已消失的原始引脚 |
| `model` | 外部模型用 `sources`、`files`、`defines` 选源码、文件摘要和宏，同时传 `--model-root DIR`。只使用快照中登记的字面量包含文件。无外部模型时两者都省略 |

每行必须提供全部输入的非负定宽整数。输出允许相同的整数、完全未知的 `null` 或与端口等宽的 `01xz` 位串。未知位要精确相符，不作通配。记录的是指定激励和模型下的观测，没有证明所有状态等价。

## 实测与反例

[判据](../experiments/stage60/README.md) `b4df9271`，执行入口 `d27efaae`、`73034c49`，旧命令缩写兼容 `ca7bad50`。

| 工程 | 核对范围 | 检出的风险 |
| --- | --- | --- |
| [两路暂停流水线](stage-60pipe.md) | 12 份网表各 4,100 个事件、1,025 个采样沿 | 错拍、漏复位、不停顿和换线均有数字首差。同时调换输入、输出和复位编码时数字一致，7 条指定引脚中却有 4 条错误 |
| [逐位掩码 RAM](stage-60ram.md) | 9,546 拍，28,637 个受检事件，4,096 个部分写位置及独立读回 | 交换写地址或掩码后，11 项读口和控制线核对仍正常，均在事件 785 数字失配。读地址换线在事件 8 失配 |
| [两种算术流水线](../experiments/stage60/results.json) | 8 份网表，每份 65,567 拍、196,702 个受检事件，覆盖全部 8 位输入对 | 重建 [F39 恒零网表](stage-59packed.md)，单元数检查即拒绝。补码与无符号网表数量相同，错用补码网表时事件 26 预期 `1ee1`、实得 `ffe1`，共 146,732 个差异事件 |

算术例 `06d2a175` 各以同一参数重建两次并由 `--check` 比对，复用独立的整数乘积历史。未指定物理引脚或外部凭据。布局、真实引脚与建立路径另见[第 59 阶段](stage-59.md)。[流水线](stage-60pipe.md)与 [RAM](stage-60ram.md) 各有完整命令。算术复测包含受影响的固定版本 Yosys 的故障，其他版本须单独比较。

```sh
python3 -m unittest discover -s experiments/stage60 -t .
python3 -m experiments.stage60 --compiler target/release/xumi \
  --model-root "${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40" --out "$(mktemp -d)/run" --compare
```

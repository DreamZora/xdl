# 59　UP5K 流水乘法的实现选择

**要保持一拍接口，仍用[一拍组合 DSP 路径](stage-54dsp.md)。工程明确需要多级流水时，用普通 Xumi 写出拍数，再显式运行 `ice40.product:external`。** 新任务把全积映射到一个组合 DSP，后续寄存器保留在普通逻辑中。不自动改变延迟，也不根据源码名或实例名匹配。

## 如何使用

[第 60 阶段](stage-60.md)起可给本页映射命令另加 `--replay CONTRACT --vectors EVENTS --model-root DIR`，在发布映射产物前核对独立的事件预期。下文命令只运行原有结构检查。

更新至 [ice40.product 1.1.0](../extensions/ice40/product/package.toml) 后重新制锁。从仓库根运行，需要 Rust release、Python 3.11+ 和验证过的 Yosys 0.52。下面选择补码乘法和三个额外中间级。

```sh
out=$(mktemp -d)
pkg=extensions/ice40/product
target/release/xumi --extension "$pkg" --emit extension-lock -o "$out/up5k.lock"
set -- python3 -m xumi_tools extensions --extension "$pkg" --locked "$out/up5k.lock" \
    --run ice40.product:external -- examples/stage59/Product.xum \
    -P MODE=2 -P STAGES=3 --compiler target/release/xumi --out "$out/map"
"$@" > "$out/first.json"
"$@" --check > "$out/rebuilt.json"
cmp "$out/first.json" "$out/rebuilt.json"
```

`$out/map/mapped.json` 可交给布线工具。`report.json` 列出 Xumi 来源、映射命令、模型依赖、物理单元和有效输出。重建一致时 `--check` 才通过。此时仿真和时序仍标为 `not_run`。原单拍 `place` 的端点合同不适用于增加的中间级。

[适配器](../extensions/ice40/product/map_external.py) `86073ac2` 使用 Yosys 随附的 `mul2dsp.v` 和 `ice40/dsp_map.v`，跳过 `ice40_dsp` 寄存器合并，复查旁路参数。它复用[通用映射检查](../xumi_tools/mapping/__main__.py)的全积来源、符号、形状、单元数与结果连通性。仍限制为 8×8 全积，使用 16×16 旁路模式。目标脚本只能通过显式调用可信包启用，普通 TOML 和 CLI 不接收综合脚本。旧 `map`、`place`、`build` 选择保持不变。原有 4 个映射和 30 份布线结果已复现，包含 10 份自动布局违例。

## 为什么保留独立路径

| 问题 | 可以观察到什么 | 处理与边界 |
| --- | --- | --- |
| [硬块内部寄存器](stage-59dsp.md) | 六种配置的 224 条边界路径有依据，数字模型另有合计 20 组内部寄存器依赖缺少延迟 | 内部建立时序仍未覆盖。另作六组等拍网表对照，外移后最小建立裕量 +3.521 ns，净增 31～48 个逻辑单元 |
| [显式寄存器链](stage-59compat.md) | 纯 Verilog 即可复现 Yosys 0.52 在合并时崩溃。YoWASP Yosys 0.72 可综合，三级时会吸收中间寄存器 | 原生工具以信号结束时现在报告 `E_MAPPING: yosys failed (SIGSEGV)`。升级或指定保留信号均需重新查网表和时序 |
| [拼接切片构成的移位寄存器](stage-59packed.md) | 两个版本的默认 DSP 推断均可正常退出、通过末尾结构检查，却给出恒零结果。两版在寄存器合并后都能查到 16 位读取无驱动 | 现有硬乘法映射检查因缺少目标单元拒绝交付。仍需独立参考回放，不能靠工具退出码或单元数判断功能 |
| [普通源码的复位行为](stage-59source.md) | 仅清零输入和输出，中间级一直前进。只复位一拍时，后续两拍或三拍仍可能未知 | 用已知位观察冷启动，另测运行中清零和在途结果。工程如需丢弃在途结果，应单独定义清零方式或有效位 |

## 直接从扩展任务产物复测

[实测程序](../experiments/stage59external/__main__.py) `63eb170e` 对[逐级声明](../examples/stage59/Product.xum)和[移位写法](../experiments/stage59packed/Product.xum)都从原生制锁开始。各自用 `--check` 重建，原样复制映射 JSON 接入独立布线器。对每份映射与每份布线后连接分别运行 65,567 拍，覆盖全部 65,536 对输入、运行中复位和非采样沿，每路 196,702 个观察点。两次全流程[归档](../experiments/stage59external/results.json)一致。刻意改坏映射会在重建时拒绝。

| 符号 | 中间级 | 第 n 沿输入交付时刻 | 中间触发器 | 每份逻辑单元 | 逐级写法建立裕量 | 移位写法建立裕量 |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| 无符号 | 2 | n+3 沿后 | 32 | 66 | +4.370 ns | +3.603 ns |
| 无符号 | 3 | n+4 沿后 | 48 | 82 | +3.747 ns | +4.194 ns |
| 补码 | 2 | n+3 沿后 | 32 | 65 | +4.702 ns | +4.117 ns |
| 补码 | 3 | n+4 沿后 | 48 | 81 | +4.251 ns | +4.706 ns |

每份另有 32 个端点同步清零触发器。两种写法合计核对 2,256 条同步数据建立路径和 448 个捕获端点。其中四份逐级写法与[源例实验](stage-59source.md)的物理结果完全相同。六份手工网表对照与这八份源码交付分开计数。条件限定为 UP5K-SG48、50 MHz、自动管脚、种子 41、[补入组合路径数据的独立 nextpnr](stage-53db.md)。未签核保持、复位、外部接口、其他工艺角或实板。

复测按 [53db](../experiments/stage53db/README.md#复测)准备固定 IceStorm、独立 nextpnr、原始数字模型和 Icarus。负例要求上述原生 Yosys 版本。新增版本须单列，不能要求修复后的工具继续复现旧故障。

```sh
python3 -m unittest discover -s experiments/stage59external -t .
ice=.worktrees/upstream/icestorm-3e2956fe
work=$(mktemp -d)
python3 -m experiments.stage59external --compiler target/release/xumi \
    --icestorm "$ice" --patched ".tools/nextpnr-up5k-0.9/bin/nextpnr-ice40" \
    --out "$work/replay" --compare
```

## 第 57～59 阶段联合回归

修订 `f54dbf16` 的[干净 Git 副本](../experiments/stage59external/python.json)运行 `python3 -m experiments.stage34 --jobs 6`，565 个模块共 2,348 项通过，无跳过。使用 Linux x86-64、本次默认 release、三个 SG13G2 工艺角与固定 iCE40 模型。独立工具重建、反例和物理结果按前述各项报告单列。

- 默认与 LLVM 21 ORC 构建分别通过 473、492 项常规 Rust 测试，另各执行 10 项默认忽略的测试。两版均通过 Clippy，`cargo fmt --check` 通过。程序 SHA-256 前缀分别为 `83e5c88a` 与 `92918245`。
- [阶段 5](stage-5.md)的 52 项全过，额外 Verilog 和 SystemVerilog 各核对 36 个配置、3,746 组向量、190 组嵌套及 38 个位宽样本。[原生扩展隔离与互操作](stage-55.md#55d-验收与复测)通过。
- [时序包](stage-57.md)、[多路流水](stage-58.md)、[内部覆盖与等拍对照](stage-59dsp.md)、[普通源码](stage-59source.md)与本页的显式任务均以候选程序重建复核。测试通过表示预期的正常和故障结果均可复现，仍保留工具故障和未覆盖时序。

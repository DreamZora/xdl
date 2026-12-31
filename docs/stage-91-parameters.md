# 第 91 阶段　参数可用范围和验证范围

**处理结果**　本阶段的三个正式组件均已去掉只由验证点构成的限制。可用范围、默认值与已验证范围分列在[标准库](../stdlib/README.md)。未落入声明范围的合法参数仍可使用。既有 1.0.1 安装包未修改。

## 26 位为什么被拒绝

[卷积量化](../examples/conv/Quant.xum)对 32 位补码输入加偏置、乘三，需要 34 位。取第 33…8 位再按原宽度舍入，仍是 26 位。换用保留额外进位的试用舍入器则是 27 位。两条路径最后才饱和到 8 位。

[第 80 阶段](stage-80narrow.md)已有 26→8 的数值和卷积对照，缺少不同用途的工程证据。[1.0.0](1.0-stdlib.md)只承诺 9→8 和 13→8，但接受更多参数。提交 `e5f32d9a` 将当时承诺的 20 组配置写成三个组件的硬约束。1.0.1 因此连 10→8 都拒绝。两个版本的窄化计算体相同。错误来自对验证证据的处理，和编译器能表示多少位没有关系。

不能为迁就旧限制先把 26 位截成 13 位。+4096 的 13 位补码会被解释为 −4096，饱和结果将从 +127 变成 −128。直接用 [Limit](../experiments/stage91/widths/Limit.xum) 的调用方式即可。

## 给自己的模块标验证范围

```xumi
module Tap[W: pos = 4, N: pos = 1](in data_in: uint[W], out q: uint[N])
    where N <= W
    @verified(W == 4, N >= 1, N <= 2)
    @verified(W == 31, N == 9)
{
    drive q = slice(data_in, N - 1, 0)
}
```

- `pos` 保证正整数，`where` 表示确实不能违反的条件，例如切片不能越过输入。即使被某条验证声明覆盖，非法配置也会先报错。
- 零个或多个 `@verified(...)` 写在端口列表和全部 `where` 之后、左花括号之前。每组至少一项，同组全部满足，组间任选一组。左侧为本模块形参，右侧为十进制自然数字面量，支持 `== != < <= > >=`。不允许可能在某些合法参数上求值失败的算术。拼错参数名即使出现在另一组也报 `E_VERIFIED`。
- 按展开后的实际值比较，默认值与显式指定同等处理。没标属性的模块不产生该类提示，也不能由此推断已验证。声明来自作者，工具不自动背书。少量样本、单次综合或某个客户工程通过不会自动扩大声明。
- 声明仅供诊断。不会生成逻辑、改变时钟或加入硬件 IR。硬件仍按实际参数检查。保持源码坐标时标注前后的同输入产物应相同，移动源码后映射会正常更新。属性不启用文件搜索，不给某个库名、协议或厂商增加特殊语义。

在上例中，(4,2) 和 (31,9) 安静通过，(4,3) 提醒后通过，(4,5) 因切片越界条件拒绝。与外置表相比，同文件声明可以直接追溯参数和定义，并跟随源码锁失效。用注释无法让拼错的形参稳定报错。

## 提示到哪里了

开发版编译 [Limit](../experiments/stage91/widths/Limit.xum) 时，未改默认参数的实际诊断如下。

```text
stdlib/std/narrow.xum:6:15: NOTICE N_UNVERIFIED_PARAMS: std.numeric.narrow {"N": 8, "W": 26} at Limit.narrow is outside declared verification coverage (W == 9, N == 8 or W == 13, N == 8)
```

| 入口 | 可观察行为 |
| --- | --- |
| 命令行 | 成功后向 stderr 报告，每个被用到的模块特化至多一次，带源码区间、实际参数、首个实例路径和验证条件。stdout、文件、网表及仿真 JSONL 不混入文字。只列来源而不展开的请求不判定参数 |
| 两种会话 | 成功且需提醒时才有 `notices` 数组，参数是精确整数。连续切换参数、编辑父层、复用子图都以当前请求为准。失败按原错误处理 |
| Rust | 工程用 `Build::notices()`，单模块用 `compile_with_timing(...).notices`。只取 Design 的 `compile` 不执行输出操作 |
| 工程、目录和编辑器 | 工程报告用 `units[name].notices`，冷构建和缓存命中都保留。工程与目录命令行使用 stderr。编辑器用信息级诊断，修正后清理 |

实现见[解析](../src/syntax/parser.rs)、[展开](../src/elab/instances.rs)、[诊断](../src/notices.rs)和[配套工具](../xumi_tools/notices.py)。同一项目共用定义的其他实例仍有各自的状态。生成坐标按源码形式显示，例如 `Top.u[0]`。

## 实际结果

| 检查 | 结果与边界 |
| --- | --- |
| [窄化引脚](../experiments/stage91/widths/__main__.py) | 1…13 位全部合法组合和 11 个附加点共 102 组。Yosys 对生成 Verilog 和独立有符号上下界比较做全部二态输入证明，检查低位、饱和、标志三个输出。包括 26→8、27→8、129→8、257→129。把饱和输出误接低位时 +4096 检出错误。0 位或 N>W 共 3 次正确拒绝 |
| [实际卷积](../experiments/stage91/widths/conv.py) | 保留原舍入，仅将限幅改用正式 `numeric.narrow`。两种实现分别核对 22,424 个样本，Quant 的二态全输入等价检查通过。Yosys 0.52 的通用单元数从 720 降到 663，调用层 Writeback 从 1962 降到 1905，525 个触发器不变。调用层只查结构，未声称整机等价 |
| [三组件逐位与成本](../experiments/stage91/widths/cost.md) | 以 `ad0f7a13` 的原名组件复测 37 组，42,506 条输入或事件。解释与四种输出综合前后共九路对照，含部分未知。原 20 组无提示，另 17 组有提示。30 组可与旧实现配对，综合结构指标相同。扩位 E>W 直接拼接定宽高位，窄化 N=1 与 N=W 另有边界实现 |
| [标注前后对照](../experiments/stage91/metadata/README.md) | UART、三层用户库和独立仲裁小例共 8 对合法配置，每侧 294 个样本，六种产物一致。7 对错误保留原诊断。另测形参误拼 |
| [独立修改](../experiments/stage91/widths/Tap.xum) | 未参加设计的 AI 得到属性规则和原先限制 W=4、N≤2 的 Tap，要求保留 N≤W 并新增一组验证覆盖。首稿与终稿一致。[独立验收](../experiments/stage91/widths/test_widths.py)对 W=1…32、N=1…W+1 共 560 组复跑，3 组静默、525 组提醒、32 组拒绝。不外推真人效率或评审结论 |

覆盖声明只改变提醒。未增加器件物理时序证据，未扩大 ORC 对超宽值的支持。9→8 输入 `0X0000000` 的饱和输出仍按已有逐位语义保守地给全 X，不能把二态证明当作四态精度证明。实验库中依赖固定级数、固定端口数或固定填充宽度的实现仍按其实际硬件边界检查。

## 更新与复测

1.0.1 不认识新属性。请同时更新程序和正式库，按[改名表](../stdlib/README.md#组件改名与迁移)调整实例引用。导入源码改动会使旧工程锁失效，应先在副本中核对来源和参数，再用 `project` 的 `--write-lock` 更新、`--locked` 验证。保留原调用源码、原程序、原库和原锁可回退。只比较版本字符串无法区分当前开发构建和已发行包，复测以程序摘要为准。

[升级和回退实测](../experiments/stage91/widths/migration.py)在同一路径先后使用 1.0.1、当前程序和库、原安装。把 LimitStage 对窄化、扩位和单槽的引用同步改为小写后，公开签名和 10 拍预期保持一致。切换后旧锁在冷热构建与两种验锁模式下共拒绝 8 次，工程和缓存均未被改写。更新锁后冷、热产物相同，恢复原锁和原程序、原库后可回退。

从仓库根运行。逐位硬件对照另需 Git 历史、1.0.1 发布程序、Icarus 12.0 和 Yosys 0.52。旧发布程序可用 `--baseline` 指定。

```sh
cargo build --release --locked --bin xumi
cargo test --locked --test verified_parameters --test parameter_notices
python3 -m xumi_tools catalog check --std --compiler target/release/xumi
python3 -m experiments.stage91.widths
python3 -m experiments.stage91.widths.conv
python3 -m experiments.stage91.widths.migration
python3 -m experiments.stage91.widths.cost --compiler target/release/xumi
python3 -m experiments.stage91.metadata
python3 -m unittest discover -s experiments/stage91 -t .
XUMI_COMPILER=target/release/xumi python3 -m unittest discover -s experiments/parameter_notices -t .
```

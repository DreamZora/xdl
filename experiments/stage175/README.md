# iCE40 无板卡交叉验证

三份[显式包](../../extensions/ice40/boardless)用于将同一组输入的 Xumi 原生仿真与外部实现对照。**外部结果只作交叉验证，不是 Xumi 原生物理实现。** [预登记](plan.md)列出拒绝和恢复条件。

## 先看计划，再授权外部验证

在仓库根用 Bash 运行。只看计划不需要安装 EDA：

```bash
xumi physical plan ice40.hx8k:route --extension extensions/ice40/boardless/hx8k \
    --project examples/mapping/xumi.toml --config split
```

查看 `missing`，核对目标包、引脚、工具和台架。执行前指定 `XUMI_PNR` 为受信的 nextpnr-ice40 路径。以下在临时目录创建新锁和交叉验证结果；命令本身不提供沙箱。

```bash
work=$(mktemp -d)
package=extensions/ice40/boardless/hx8k
xumi extensions --extension "$package" --write-lock "$work/task.lock"
args=(ice40.hx8k:route --extension "$package" --locked "$work/task.lock"
      --project examples/mapping/xumi.toml --config split
      --part hx8k --package ct256 --param seed=41 --require decoded_replay
      --input model=/usr/share/yosys/ice40/cells_sim.v
      --input tiles=experiments/stage135/tiles.toml --input bench=experiments/stage175/lanes_tb.v
      --tool yosys=/usr/bin/yosys --tool nextpnr="$XUMI_PNR" --tool icepack=/usr/bin/icepack
      --tool iverilog=/usr/bin/iverilog --tool vvp=/usr/bin/vvp)
xumi physical plan "${args[@]}"
xumi physical crosscheck "${args[@]}" --trust --out "$work/reference"
xumi physical crosscheck "${args[@]}" --trust --out "$work/reference" --check
```

其余两份任务均将 `--project … --config split` 换成 `--input source=… --input image=experiments/stage36a/data.hex --tool abc=/usr/bin/yosys-abc`，并按表选择任务、器件、封装和台架。UP5K 不传 `tiles`，只要求 `--require routed_replay`。Yosys 使用同目录的 ABC。

| 任务与封装 | 源码及台架 | 每个种子的独立核对 |
| --- | --- | --- |
| `ice40.hx1k:route` · tq144 | [掩码 RAM](../stage39b/Manual.xum) · [ram_tb.v](ram_tb.v) | 25 MHz、84 引脚、3,079 次输出观察，逐位核对 4,096 位初值。映射模型按物理写钟检查 736 次非空写入、5,952 位及实际存储字。 |
| `ice40.hx8k:route` · ct256 | [split 工程](../../examples/mapping/xumi.toml) · [lanes_tb.v](lanes_tb.v) | 100 MHz、50 引脚、1,043 次输出观察。两个计数器分别步进 1 和 3，核对回绕、复位及两对重复输出。 |
| `ice40.up5k:route` · sg48 | [双钟查表乘法](../stage154/lookup.xum) · [lookup_tb.v](lookup_tb.v) | 双钟 20 MHz、31 引脚、2,399 次输出观察。映射 RAM 测 121 次实际写入；另核对 RAM 的 16 条输出弧、50 个输入端点及 100 个时序检查，组合乘法的 204 条弧。 |

## 从新目录复验全部条件

GitHub Actions 在 Linux x86-64 宿主编排：Python 3.11+、bubblewrap、Yosys 0.52 与相邻 ABC、Icarus 12、IceStorm 及其芯片数据库、nextpnr-ice40 0.9 和[组合乘法时序补丁](../../docs/stage-53.md)。使用对应 Yosys 的原始模型，按[原始引脚冷启动实验](../../docs/stage-53io.md)选择 Verilog-2005。UP5K 布线模型另用[标量引脚适配](../../extensions/ice40/boardless/up5k/dsp_pins.v)，只支持本配置。

```bash
XUMI_ICE_ROOT=/usr XUMI_PNR="$patched_router" \
    bash experiments/stage175/check.sh "$XUMI" "$RUNNER_TEMP/evidence/stage175"
```

[验收脚本](check.py)先在无 EDA、无 Python、无仓库的隔离环境内制锁、检查缺失工具并运行原生仿真，再仅挂载指定的 EDA、模型和运行文件做交叉验证。每份任务固定引脚、运行种子 1、7、41。错模型、错初值、错误封装、未提供的解码能力、缺失 DSP 弧、串用其他种子报告、篡改 RAM 配置位、位流、回执和更换工程配置都须拒绝。恢复后重建种子 41，逐文件核对原交付未变。

新目录中 `summary.json` 记录修订、工具版本、资源、频率与失败恢复；`器件/种子/` 保存 `task.json`、`physical.json` 和配置恢复或时序覆盖报告。HX 在解包后还原逻辑与 RAM 配置，复用原布线图回放，不是独立路由解码。UP5K 仅核对位流逐字节往返，未做解码后的行为回放。频率只作同域建立估计，不含保持、外部 I/O 或签核；实板烧写、启动和电气行为均为 `not_run`。

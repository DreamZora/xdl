# 双 RTL 映射验收输入

按[路线图](../../docs/roadmap.md#映射前置验收)固定观察对象。只检查命名逻辑对象和可观测连接。输出位置从实际生成文件核对，不能依赖行尾注释。

| 输入与源位置 | 应检查的交付 |
| --- | --- |
| [TraceTop](../../examples/mapping/TraceTop.xum#L7-L12) | `left` 和 `right` 共用 `TraceLane$STEP$1`，两条完整路径有各自的 `count[7:0]`。输入 `data_a/b` 对应左右 `data`。输出 `a/b` 分别由 `left.value/right.value` 驱动，对应父级 `left$value/right$value`。副本走 `twin` |
| [TraceLane](../../examples/mapping/TraceLane.xum#L6-L12) | 名为 `count` 的寄存器在复位后从 0 开始，每拍模 256 加 STEP。两个加法 `add_a`、`add_b` 各自连接到输出，同一实例内可合并，不得混用左右状态。`unused` 的异或无消费者，可删除。在两种原始 RTL 中三者均应存在 |
| [顶层](../../examples/mapping/board.xumt)与[右路](../../examples/mapping/right.xumt) | 默认场景只有一个 10 ns 主钟。两路 `clk` 均接顶层，只有右路带外置子约束。只改 `data_a` 的最大输入预算要拒绝旧映射，RTL 和硬件保持不变 |
| [Core32](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/rv32/Core32.xdl#L2-L29) | 核实 `clk`、`req_valid`、`addr[31:0]`、`pc[31:0]`、`phase[2:0]`、`ip[31:0]`、`instruction[31:0]` 的声明、位与角色。`dec.insn` 和 `imm.insn` 均读 `instruction`，`regs` 接同一根时钟 |

## 基线复测

从仓库根执行，双 RTL 分别检查。时序报告须列出 `TraceTop.left` 和 `TraceTop.right`，共用定义只有一份。

```sh
cargo build --release --locked
set -- examples/mapping/TraceTop.xum --lib examples/mapping/TraceLane.xum \
    --timing examples/mapping/board.xumt --timing examples/mapping/right.xumt
target/release/xumi "$@" --emit timing
target/release/xumi "$@" --emit sv
target/release/xumi "$@" --emit v --no-source-comments
target/release/xumi "$@" -P RIGHT_STEP=2 --emit ir
```

## 首错与恢复

- 移动源注释后，行列应跟随，名字与去掉注释的电路不变。`RIGHT_STEP=2` 仅右路换特化。按每次编辑、撤销、重做的顺序逐步比较常驻与干净构建。
- 交换 `a` 和 `b` 的驱动，保持 `copy_a/b` 不变。用两路不同数据，首个可区分拍应在 `a` 读到右路结果。追到 `TraceTop.right.value`，预期为 `TraceTop.left.value`。只看语法或位宽无法判错。
- 用旧映射配修改后的源码、约束或 RTL 文件，再恢复。输入错配必须拒绝。独立保存优化前后对象和实际位连接，只有可证明的删减才记为删除。缺少对应证据要标未跟踪，删除与未跟踪均不计入存活对象覆盖。

## 完整复测

需 Python 3.10+、Icarus、vvp 和 Yosys。两种 RTL 均先独立解析，测试台使用同一组手写预期。时序文件和故障输入只写入临时目录。以下命令中的 `--compiler` 指向本次构建。

```sh
cargo build --release --locked
cargo test --locked --test rtl_map --test map_cli
python3 -m unittest discover -s experiments/rtl_map -t .
python3 -m experiments.rtl_map --compiler target/release/xumi --json target/rtl-map.json
cmp docs/measurements/rtl-map.json target/rtl-map.json
```

最后一行用于相同工具和构建。若有差异，分别检查编译器摘要、Yosys 版本、实际定位和位连接。`audit.py` 回读两个文件中的每个声明、驱动、调用、引脚和生成线位置，核对硬件图及预先指定的对象。`behavior.py` 用与 RTL 无关的模运算和复位序列检验功能。`lowering.py` 按原尺寸双实例工程核对 Yosys 输出，要求每个快照都有足够证据，缺项即失败。每个快照的位编号仅在所属模块内有效。

实际结果与接口用法见[映射验收](../../docs/stage-rtl-map.md)。规模保护另按[边界测试](../../docs/scale-baseline.md)复测。

## 复测联合生成耗时

手动运行 [CI](../../.github/workflows/ci.yml)，指定待测分支和完整的祖先提交。普通 PR 不额外构建基线。

```sh
gh workflow run ci.yml --ref "$branch" -f rtl_baseline="$(git rev-parse "$base^{commit}")"
# 工作流成功后，用该次运行的 ID 取回原始样本
result=$(mktemp -d)
gh run download "$run_id" -n rtl-map-bench -D "$result"
echo "$result/rtl-map.json"
```

在 Linux GitHub Actions 的同一运行器上，以相同 Rust 工具链和 `cargo build --release --locked --bin xumi` 配置分别构建修改前和候选程序。两份构建结束后，从候选仓库根执行，需 Python 3.11+ 和 GNU time。下例的 `old`、`new` 为程序路径，`base`、`GITHUB_SHA` 为实际完整源码修订，报告文件不能已存在。

```sh
python3 -B -m experiments.rtl_map.bench "$old" "$new" \
    --base-rev "$base" --candidate-rev "$GITHUB_SHA" --out "$RUNNER_TEMP/rtl-map.json"
```

[基准](bench.py)取 [TraceTop](../../examples/mapping/xumi.toml) 的共享子模块与 [R8Top](../../examples/r8/system.toml) 的 17 份源码和两份镜像。固定配置 `export` 不接受外置约束，故各组统一不传 `.xumt`。以旧版逐目标冷生成的文件核对联合输出，另按设计检查父级驱动 `left$value`、`transmitter$tx` 的实际坐标。每个计时样本在计时结束后逐字节比对产物和完整回复。

- 新进程：分别交付 SV、V、双格式 map，核验三者，另测固定 SV 导出整包。计时从启动到退出，含写盘，不含复读。新增 `pair` 仅测候选 `--emit sv --map -o design.sv`，对照原 SV 和旧 map 的 SV 投影；与双格式映射交付内容不同，不计同合同加速比。
- V1：每进程分别发送首次请求、原样热请求、叶模块前插入一行注释的覆盖请求。测单独 SV、SV + V + map，TraceTop 另测加上两级 RTLIL 和 netmap 的六产物请求。每条从写入到收齐整行，首次含启动余量，`start_to_reply` 从创建进程前计到首个回复收齐；排除 Python 解码和比对。编辑态与同样修改的干净生成结果核对。
- [同版副本控制](../../docs/stage-143-perf.md)：A、R 为两个独立基线副本，B 为候选。在可用逻辑核的首尾各串行测一窗，每窗 12 轮，六种顺序各两次。报告含原始墙钟、子进程 CPU（ns），独立 CLI 峰值（每窗另测 3 次 GNU time）和 V1 三次请求后的累计 VmHWM（KiB）。时间另列最近秩 P95（12 轮中最大值），峰值另列最大值。`change` 为各轮 B/√(AR) 的中位数减一，正值表示增加；`noise` 为 exp(median(|ln(A/R)|)) − 1。两窗都增大超过 5% 且超过同版波动时优先排查。本项是共享运行器的端到端观测，不代替渲染次数检查或[低干扰交付验收](../../docs/delivery-validation.md)。

归档样本与摘要见[交付记录](../../docs/rtl-map-delivery.md)。从仓库根用 `gzip -dc "experiments/rtl_map/evidence/$run_id/rtl-map.json.gz" | jq '.summary[] | select(.action == "sv+v+map")'` 读取两窗结果。

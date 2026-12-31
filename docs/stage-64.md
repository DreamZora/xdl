# 64　带缓冲与在途事件的双时钟子系统

**三文件工程在联合复位约定下交付了 149 项，另 19 项按约定取消。单独清除任一侧会破坏翻转位握手。** 这个错误在链路排空后仍能出现。静态时序和数字协议需要分别验收。

## 先按工程行为核对

[BufferedMeter](../examples/stage64/BufferedMeter.xum) 由两侧计数、[三项等待队列](../examples/stage64/EventQueue.xum)和[单项在途握手](../examples/stage61/Toggle.xum)构成。队列存的是无载荷事件，用两位表示占用量。两根同步复位同时断言，等两边都看见有效沿，再允许分别释放。跨域传递时，采样和交付以各自时钟的沿前状态决定。

| 验收 | 观测 | 能说明的范围 |
| --- | --- | --- |
| [64a 数字行为](stage-64flow.md) | 13,052 个事件，410 次同时沿。168 次接受，149 次交付，16 项排队中及 3 项传送中取消 | 解释器和四种输出综合前后对照全部 10 个输出位，另验五个源码变异和非法直连 |
| [64b 静态时序](stage-64sta.md) | 77 对实际端点。六种场景、三个角，2,760 项实测及 12 项豁免 | 10 ns 和 20 ns 相关理想主钟的最差建立裕量 +7.798390 ns，保持 +0.137666 ns。故意收紧约束后出现 160 项违例。12 次错误 SDC 均拒绝 |
| [64c 映射后回放](stage-64map.md) | 14 个触发器、41 个组合单元。三个角的数字模型相同，逐事件与独立预期对齐 | 单元数相同的位序、时钟和复位错接均能检出。复位错接通过了全部 22 项直连检查，仍有 180 个事件错误 |
| [64d 联合复位](stage-64guard.md) | 四组单边清零均在请求时拒绝，两组联合清零通过 | 交付奇数项后单独清任一侧，事件 34 违反约定，事件 41 出现额外待交付项，事件 44 虚假交付。偶数相位会掩盖问题 |
| [64e 存储变体](stage-64ram.md) | 接收域记录本地样本。解释器 21,248 项，硬 RAM 与寄存器展开各查 21,243 项 | 复位后读遍 256 个地址。iCE40 直接 RTLIL 映射为 1 个硬块，位级路径用 4,096 个存储触发器。前五项等待两域完成首次复位，未计入物理回放 |

[复位预算复测](stage-63.md#交付复核)另把两根预算迁入[同一份约束](../examples/stage63/buffered.xumt)。两域各有 8、6 位受控寄存器。只收紧发送侧预算，三角各 8 项建立检查转为违例。该组与上表中的发送复位反例使用同一设计，不重复计数。

[存储变体](../experiments/stage64ram/BufferedMeter.xum)的采样总线在接收域本地，没有把多位数据直接跨域。两种实际映射只计数字行为，未执行布线或容量验收。SG13G2 任务没有对应的存储时序弧，明确报 `E_UNMODELED`。上表 77 对端点只适用于无 RAM 工程。

## 从仓库根复测

按[时序包](stage-57.md)准备三个 Liberty 角和 OpenSTA，按[硬 RAM](stage-60ram.md)准备 iCE40 模型、Yosys 和 Icarus。设置 `XUMI_LIBERTY` 和 `XUMI_ICE_ROOT` 后，仅在可信工程、包和工具环境下运行。

```sh
cargo build --release --locked --bin xumi
cargo test --locked --test reset_budget --test io_budget --test timing_hierarchy
sh experiments/stage63/recheck.sh target/release/xumi
```

[脚本](../experiments/stage63/recheck.sh)输出新的交付目录。它会复核 63 的默认写法及首稿、64 的所有子项。历史编译器对照和新进程计时按 [63](stage-63.md) 另跑。单独检查一次交付时，把打印的目录赋给 `work`。

```sh
python3 -m experiments.stage64guard "$work/flow/vectors.jsonl" \
  --replay "$work/map/typ_1p20V_25C/replay.json"
```

这一检查只验证工程输入约定、输出及与可信回放结果的关联。它不会修改硬件以支持独立重启。需要单侧重启时必须先规定撤销、交付和恢复的责任，见 [F41](language-feedback.md#f41-单侧复位与在途交付)。

## 第 63 至 64 阶段联合回归

修订 `76d85ebb` 的[干净 Git 副本](../experiments/stage63/python.json)运行 `python3 -m experiments.stage34 --jobs 6`。597 个模块共 2,444 项测试通过，无跳过。使用 Linux x86-64、默认 release、三个固定 SG13G2 工艺角与 iCE40 数字模型。

- 默认与 LLVM 21 ORC 构建分别通过 480、499 项常规 Rust 测试。另各执行并通过 10 项默认忽略的规模、存储与性能探针，合计 490、509 项。两版均通过 Clippy，`cargo fmt --check` 通过。两份 release 的 SHA-256 前缀分别为 `cab4da59` 和 `92439d7d`。
- 关闭默认特性后通过核心构建检查，单独启用 `reset-budgets` 时 7 项复位预算回归也通过。[第五阶段](stage-5.md)的 52 项候选检查和[扩展隔离验收](stage-55.md#55d-验收与复测)通过。
- [联合复测脚本](../experiments/stage63/recheck.sh)在默认版通过 11 组共 52 项单测，重建时序、数字回放与复位故障。另复跑 [57](stage-57sta.md)、[61](stage-61.md)、[CDC](stage-61cdc.md) 和 [63 的三组编译器](stage-63cross.md)对照。独立首稿只作回放，未新增独立样本。重现预期的违例与拒绝也属于回归测试成功，验收范围以各表为准。

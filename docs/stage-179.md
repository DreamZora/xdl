# 第 179 阶段：让多段通路沿用端口的实际类型

以前在步骤表抄写 `width: 14`，可以同时接上 2×3 阵列和 3×2 阵列，也无法区分同宽记录中的字段。现在把这条规则换成一个明确的端点。下面的[采集路径](../experiments/stage179/frame/spec.json)从 [producer](../experiments/stage179/frame/producer.xum) 的 `dst.data` 取得记录：

```json
{
  "top": "frame_path",
  "chain": {
    "payload": {"source": "producer.xum", "port": "dst.data"},
    "clock": "clk", "reset": "rst", "max_state": 113,
    "steps": [
      {"name": "spill", "component": "std.stream.cut", "params": {"MODE": 2}, "max_state": 36},
      {"name": "pick", "component": "std.stream.group_arbiter", "lanes": 2, "max_state": 3},
      {"name": "store", "component": "std.stream.ram_fifo", "params": {"D": 3}, "max_state": 74}
    ]
  }
}
```

从仓库根执行：

```sh
p=experiments/stage179/frame/spec.json
work=$(mktemp -d)
xumi wiring plan "$p" --library-root stdlib
xumi wiring emit "$p" chain --library-root stdlib > "$work/frame_path.xum"
xumi wiring check "$p" "$work/frame_path.xum" --library-root stdlib
```

## 两种独立的检查

- **布局。** `source` 相对合同解析。独立 `.xum` 采用默认参数；含依赖或多个配置时用 `{"source":"xumi.toml","config":"wide","port":"dst.data"}`，按工程规则处理锁、顶层和依赖，不跑工程测试。端口可以是输入或输出，用逻辑字段名，不猜扁平引脚。检查器取实际特化后的公开端口签名；生成器在新模块内重建必要的局部记录、枚举和数组，不导入其他模块的声明。参数、坐标和内部字段不会对通用段开放。
- **连接。** 只有布局正确还不够。同样都是 `Reading`，不能用第 1 路代替第 0 路。检查器逐端核对数据、尾标、有效和反向就绪的实际驱动，并比较例化组件、参数、时钟和状态预算。合同约束的是通路内部；外层仍须检查生产者实例、提交和副作用。端点声明本身不例化生产者。

`plan` 的 `candidates[0].payload` 与 `check` 的 `chain.payload` 列出端点、实际参数和完整布局。`candidates[0].contract` 可单独保存后交给 `wiring check` 或草稿审阅，无需原生产者；它只核对当时的布局与逐端接线。重新核对当前端点、组件参数、时钟或状态预算时使用原步骤表。

## 生成的硬件

仅有显式步骤才会生成硬件。无仲裁时所有段的 `T` 都是原载荷。上例中，入口是低位在前的 `Lanes[2]: Reading`；仲裁器使用 `T = Reading`。仲裁前每路的反压槽以及仲裁后的 RAM 队列均使用 `T = Beat`，它把尾标放在数据上方。尾标随实际被接受的数据经过等待和换源。通用组件只传递完整的值。按位宽接线继续使用[原入口](stage-169.md)，不得把 `width`、`width_param` 混入具名路径。

[分段写回](../experiments/stage179/writeback/spec.json)使用显式项目库中的不透明邮箱，两个时钟分别接同步高复位。若换钟组件接收单个异步断言、同步释放的高复位（如 `std.stream.crossing`），在 `chain` 指定 `"mode":"async_sync"`、`output_clock`，不指定 `output_reset`。两侧均为上升沿；不能凭两个域的声明推断数据已安全换钟。

## 如何判定修改有效

[公开判据](../experiments/stage179/README.md)先固定手写电路和独立输入。下表列出必须复现的预期；状态为展开后的逻辑位数，非综合后寄存器数。

| 样例 | 唯一的字段修改 | 路径状态 | 满载首项 / 稳态间隔 | 阻塞 20 拍时容量 |
| --- | --- | ---: | --- | --- |
| [采集帧](../experiments/stage179/frame/plan.md) | 标记 2 → 4 位 | 101 → 113 | 1 / 1 拍 | 5；撤去一路槽降至 4 |
| [分段写回](../experiments/stage179/writeback/plan.md) | 票号 4 → 5 位 | 50 → 53 | 同相同频 4 / 7 拍 | 2；撤去末级槽降至 1 |

采集工程需同步修改顶层参数，写回工程不用修改顶层；两者的手写路径都另需同步一份声明。生成路径只重建文件，不改步骤表。两条独立支路应保持原行为。验收另查阵列坐标、尾标、帧和及四个最终写回字；不能用相同的状态数量代替这些检查。

[Rust 接线回归](../tests/wiring_typed.rs)与[隔离复验入口](../experiments/stage179/README.md#复查)分开检查命令合同和实际交付。

## HX8K 实测：四档设计都满足同域 50 MHz 建立目标

[GitHub Actions 53141781561](https://github.com/DreamZora/xumi/actions/runs/53141781561/job/164560994638) 使用修订 `0b0f236382943ecae510237835075ddde50eb871001bd55c313e8cdda4de296d`。下表按**手写 → 生成**列出同档成本；路径是种子 1、7、41 的最差同域数据路径，双钟按发送 / 接收顺序。器件为 iCE40 HX8K-CT256，直接引脚，不加装载器。

| 字段配置 | 顶层触发器 | 映射 LUT4 | 布线后 LC | 最长路径（ns） |
| --- | ---: | ---: | ---: | --- |
| 采集标记 2 位 | 117 → 117 | 164 → 165 | 254 → 255 | 6.955 → 7.656 |
| 采集标记 4 位 | 129 → 129 | 178 → 178 | 278 → 278 | 8.148 → 8.188 |
| 写回票号 4 位 | 71 → 71 | 41 → 41 | 108 → 108 | 4.498 / 5.086 → 4.498 / 5.086 |
| 写回票号 5 位 | 74 → 74 | 43 → 43 | 113 → 113 | 4.442 / 5.597 → 4.442 / 5.597 |

四种输出（Verilog、SystemVerilog、字级与门级 RTLIL）各自通过综合前后回放，同档手写和生成版的通用综合触发器、组合单元与逻辑深度相同。SV 经 Yosys 0.52 映射到器件后，**窄采集版多 1 个 LUT4、1 个 LC**；同种子路径变化依次为 −0.154、+0.974、−0.098 ns。24 次布线中最小同域建立裕量为 11.812 ns，出现在宽采集生成版的种子 41。逐格式与逐种子结果、工具版本见[原始报告](../experiments/stage179/evidence/53141781561/report.json)。

每次映射后、布线后和位流独立反解后均按引脚核验，采集每版 179 个采样点、写回每版 735 个，首次复位前不判定。24 份反解结果合计核对 10,968 个采样点。两档采集生成版调换接收方两根授权引脚，在第 3 个采样点均发现 `grant` 期望 `01`、实得 `10`；恢复引脚后各重放 179 点通过。

[外部器件对照](../experiments/stage179/hardware/README.md)使用 nextpnr-ice40 0.9、[IceStorm](https://github.com/YosysHQ/icestorm/tree/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7) 和 Icarus 12.0。小容量存储均映射为逻辑单元，未验证硬 RAM 模式。保持、外部 I/O、复位恢复移除、跨域可靠性以及实板烧录、上电和电气行为均为 `not_run`。[两套解包程序](https://github.com/DreamZora/xumi/actions/runs/53143115477)在 `6bae1e72` 分别通过[采集帧](../experiments/through183/evidence/53143115477/179.frame.json)和[分段写回](../experiments/through183/evidence/53143115477/179.writeback.json)的逐笔核验。

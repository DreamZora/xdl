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

执行 [Rust 接线回归](../tests/wiring_typed.rs)、[无 Python 与硬件复验](../experiments/stage179/README.md#复查)。数字结果由 GitHub Actions 实测，未回传前不以预期值判通过。iCE40 HX8K 无板卡，仅按[硬件报告](../experiments/stage179/hardware/README.md)区分逻辑、模型、布线、时序和位流反解，实板与电气行为为 `not_run`。

# 用独立合同发现存储端口变化

把[滤波器](../experiments/stage132/coefficients.xum)的读钟从下降沿改成上升沿，电路仍可编译，宽度、引脚和存储位数都没变。若系数必须在下降沿更新到读输出，可把这个要求和存储字的位序一起提交为[端口合同](../experiments/stage132/contract/coefficients.json)。

```sh
xumi=target/release/xumi
d=experiments/stage132
"$xumi" memory "$d/coefficients.xum" --check "$d/contract/coefficients.json"
sed 's/falling(clk)/rising(clk)/' "$d/coefficients.xum" > target/coefficients.xum
"$xumi" memory target/coefficients.xum --check "$d/contract/coefficients.json"
```

第一条检查返回 `matched`。第二条返回 2，在 `differences[0]` 中定位到 `coefficients.taps` 的 `read` 端口（第 13 行）；`expected.control.edge` 为 `Falling`，`actual.control.edge` 为 `Rising`。这是端口使用处，不是域声明行。恢复原文件后重新检查即可。

## 怎么写合同

用模块接口和协议要求写预期，独立于待查的实现。无 `--check` 时仍输出原来的 [`xumi-memory-v1` 报告](stage-132.md)，可查展开后的实例路径与命名。不要从待查版本自动抄一份当作正确答案。

根对象只含 `format: "xumi-memory-contract-v1"`、顶层模块名 `top` 和存储体列表 `banks`。每项有六个键：

- `path` 是从顶层开始的完整实例路径，如 [`routing.table.entries`](../experiments/stage132/contract/routing.json)。每条路径只能出现一次，列表顺序不限。
- `depth` 为行数，`width` 为每行的位数。
- `word` 含 `type`，具名类型还要列完整的 `layout`，包括各层字段、位序、数组形状或枚举表。按完整对象比较，字段数组顺序也要一致。
- `read` 含 `mode`、`latency` 和 `control`。组合读 `read_now` 是 0 拍，`control` 为 `null`；同步读是 1 拍。
- `write` 含 `mask_bits` 和 `control`。无掩码写用 0，逐位写用整字宽度。无写口的 ROM 用 `"write": null`。

两端分别给出 `control` 的逻辑域名、时钟、采样沿、复位信号、模式和极性。没有复位时按逻辑报告写 `"reset": null, "reset_mode": "Sync", "active_high": false`，后两项不表示有真实复位。合同里省去源码路径和行号，移动代码不改变匹配。

## 如何判读

结果为 `xumi-memory-check-v1`，`checked` 统计双方同名的存储体数量，包含属性不符的项。自动检查只接受退出码 0。

| 退出码 | 结果 | 操作 |
| --- | --- | --- |
| 0 | `matched` | 所有路径和约定属性都一致 |
| 1 | 输入错误 | 检查标准错误。合同 JSON、重复键、重复路径或外层格式错误报 `E_MEMORY_CONTRACT` |
| 2 | `mismatch` | 查 `missing` 中消失的路径，以及 `differences` 中的顶层或属性差异；同时检查 `uncovered` |
| 3 | `incomplete` | 只有额外的存储体未覆盖，逐项审阅 `uncovered` 再决定是否更新合同 |

核对的是逻辑端口，不比较镜像内容、地址或数据驱动表达式、实际写入、外接仲裁和物理资源。还需用[轨迹与写沿](../experiments/stage132/README.md)验证行为；读写时钟的名称和沿都正确也不证明避开了器件的异步碰撞窗口。

[隔离复测](../experiments/stage132/contract/README.md)在 `3340e76e` 上对路由表和系数表注入六种可编译的错误，逐一查到相应端口或类型，并在修复后恢复原报告。[命令回归](../tests/memory_contract.rs)另测组合 ROM 反序、数量不变的换名、重复键与同宽记录改名。

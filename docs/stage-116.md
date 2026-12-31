# 第 116 阶段　用一条 connect 连接方向接口

在组合模块或 `sync` 的 `let`、`inst` 段写 `connect src -> dst`。左边向右边发送前向字段，反向字段自动从右向左接回。下面的 `data` 和 `valid` 来自 `src`，`ready` 来自 `dst`。没有寄存器、仲裁、缓冲、跨域同步或隐式类型转换。

```xumi
module passthrough(sink src: Transfer, source dst: Transfer) {
    interface Transfer { out data: sint[8], out valid: bit, in ready: bit }
    connect src -> dst
}
```

## 连接不同的实例

[可停顿流水顶层](../experiments/stage116/pipeline.xum)保留时钟、复位、清空和逐级暂停的具名参数。每次静态展开后，第一条连接接收顶层数据，后续连接把上一级的输出接到下一级，最后一条连接驱动顶层输出。

```xumi
for i in N {
    inst u[i] = slot[W = W](clk = clk, rst = rst, flush = flush,
        stop = bit_at(stop, i))
    if i == 0 { connect src -> u[i].src }
    else { connect u[i - 1].dst -> u[i].src }
}
connect u[N - 1].dst -> dst
```

从仓库根运行。第 1 级的数据来自第 0 级，第 0 级的反压来自第 1 级。在映射中查看 `pipeline` 下 `u$gen$1` 的 `src_data` 和 `u$gen$0` 的 `dst_ready`，两者都指向第 11 行，收发端的列号相反。

```sh
cargo build --locked --release --bin xumi
target/release/xumi experiments/stage116/pipeline.xum \
  --lib experiments/stage96/slot.xum -P N=3 -P W=8 --emit netmap
```

- **方向。** 左端必须是当前模块的 `sink` 或直接子实例的 `source`；右端必须是当前模块的 `source` 或直接子实例的 `sink`。第 116 阶段要求子实例在同一个块中声明；从[第 140 阶段](stage-140-connect.md)起，两个端点的实际域都须匹配连接所在的块。实例坐标必须在展开时可求值。锁存块仍使用 `follow`。
- **匹配。** 两个模块各自完整声明接口。接口类型名和声明顺序可以不同，字段集合、各字段相对于接口的方向、类型和位宽必须相同。`bit` 与 `uint[1]`、`sint[W]` 与 `uint[W]` 都不等价。需要增减字段、改宽或改变数据时，这一对端点用逐脚接线。
- **驱动。** `connect` 放在写存储、通道操作、`next` 和 `drive` 之前。可以混用普通实参和逐字段驱动，但同一接收引脚只能驱动一次。双向依赖不等于存在组合环，是否成环按实际可达引脚判断。已有名为 `connect` 的端口或信号仍可用。
- **展开。** 每个特化模块的 `connect` 合计最多展开 65,536 个字段、16 MiB 的接线名称。静态循环仍受原有展开预算限制。映射中的接收端 `source` 和发送端 `actual` 取各自的接口名位置，具体字段定义仍在 `interface_pins` 中。

## 对照和反例

独立场景预登记 `9985029e`。公开判据 `fac5e0a0`，两类调用 `32c2b517`，结果 `eb9d87bf`，Rust 候选冻结于 `ebddfc5a`。用[编译器回归](../tests/interface_connect.rs)检查类型、方向、漏项、重驱动、跨域、组合环、正反向引脚坐标与改参后错误恢复。独立题与公开输入分开，见[保留工程和配对修改](stage-116-hold.md)。

- [联锁](../experiments/stage116/control.xum)中 8 处逐字段接线改为 2 处接口对。给两端新增反馈字段 `tripped` 后，逐脚写法还要加 2 条驱动，遗漏会报 `E_MISSING`；两条 `connect` 不用动。两版端口次序、2 位状态和 8 个组合单元一致。
- [流水](../experiments/stage116/pipeline.xum)共用一份接口。顶层 6 个接线位置改为 3 个，省去 6 个辅助绑定。5 级 17 位配置展开后的 18 个接收引脚由 6 个接口对连接，仍是 90 位状态、127 个组合单元和 13 级组合逻辑。反压路径仍为 10 级，连接语法不会替工程截断路径。
- 对同型接口交换左右两套联锁仍然合法。独立[来源合同](stage-106.md)定位到 `control.xum:10:27–30`；解释器和四格式综合前后均在第 30 拍沿前看到 `right_blocked` 应为 1、实际为 0。撤销后恢复。要确认“哪一组”，仍须保留来源或事务判据。

[五档实测和复跑命令](../experiments/stage116/README.md)共核对每种写法 2,514 拍。四种输出综合前后 80 条正常回放，另有 8 条同型对调故障回放。成本取通用逻辑网表，不能推断器件频率。Rust 短测用 `cargo test --locked --test interface_connect --test native_interfaces --test static_generate --test multiclock_hierarchy`；关掉静态生成时另跑 `cargo test --locked --no-default-features --features interfaces --test interface_connect --test native_interfaces`。

# 第 150 阶段：让接线同时满足容量、首笔延迟和时钟要求

**如需在接收端停顿时接受三笔，并在恢复正常供需后尽早交付，先查三槽 FIFO。若允许三级流水，比较实际组合路径再选。** [8 位示例](../experiments/stage150/local.json)的两个实现都满足合同。FIFO 声明 26 位状态，空载首笔交付距接受 1 拍；三级流水声明 27 位，首笔间隔 3 拍。后者综合后少 17 个组合单元，最长组合链从 8 级减至 6 级。见[逐笔交付和综合对照](stage-150-physical.md)。

## 先规划，确认后才生成

从仓库根运行。配置给出两端的名称、时钟和宽度，以及共同高有效复位。无须为编译器或仿真器另装脚本。

```sh
x=target/debug/xumi
d=experiments/stage150
out=$(mktemp -d)
"$x" wiring plan "$d/local.json" --library-root stdlib
"$x" wiring emit "$d/local.json" pipeline --library-root stdlib >"$out/pipeline.xum"
"$x" wiring check "$d/local.json" "$out/pipeline.xum" --library-root stdlib
"$x" wiring emit "$d/cross.json" crossing --library-root stdlib >"$out/crossing.xum"
```

- `plan` 在内存生成候选，按显式传入的源码根编译，实际探测通过才列入 `candidates`。不改工程。缺库、时钟配置不合、时延或容量不符的方案列入 `rejected`。无解时指出两端并以 `E_WIRING` 退出 1。
- `emit` 只对指定的 `choice` 重新编译并核对，成功后向标准输出写普通 Xumi，失败不输出模块。用新文件接收；shell 会在命令执行前清空重定向目标。已有时钟、额外缓冲和适配不会被工具自动接入工程。
- `check` 可以直接检查手写模块。给现有的[来源合同](stage-126-wiring.md)增加一个 `stream`，同一编译快照核对正向、反向来源及实际行为。仅写 `stream` 不要求内部使用某种实现，不自动限制内部路径名。要约束这些路径应同时写 `links`、`instances` 或 `checks`，见[双路示例](../experiments/stage150/pair.json)。规划文件只需 `top` 和 `stream`，不含特定实现的路径规则。

## 一条合同约束哪些行为

```json
{
  "top": "relay",
  "stream": {
    "from": {"port":"src","clock":"clk","width":8},
    "to": {"port":"dst","clock":"clk","width":8},
    "reset": "rst", "mode": "sync",
    "capacity": 3, "latency": [1,3]
  }
}
```

顶层入口为 `sink`、出口为 `source`，每端都有 `data`、`valid` 和反向 `ready`。逐项按编译器的接口元数据查出实际引脚、方向、位宽、上升沿时钟和复位信号，不按下划线推断。等宽载荷还要求两端类型与布局相同。两端都用高有效复位：`sync` 同步，`async_sync` 异步断言、按域同步释放。一次检查一条路径，其他输入固定为零。对多路系统逐条给独立合同，并用协议测试覆盖并发。

`sampled` 来自两次各自从复位开始的有界事件探测。先在复位有效时推进一沿，再释放并空跑八沿。双钟探测时两个时钟同频同时上升，没有测最坏相位差。握手按上升沿前的值采样。

1. 持续供数且接收端一直就绪。`latency` 是首笔输入握手到首笔输出握手之间的目标沿数，接受沿不计、交付沿计入，同沿直通为 0。合同给的是闭区间，不约束后续每笔的等待。
2. 接收端先不就绪，至少接受 `capacity` 个完整源字后才放行。输出 `capacity_at_least` 为见证的下界，不能反推最大容量。变宽先收到的项放在最低位，窄化从最低位开始分发。两次都检查有效载荷、停顿保持、次序及排空，未完成完整分组不计一次交付。

探测按输入数、对应输出数及延迟上界限制工作量，三者之和不超过 65,536，乘最大端口位宽不超过 64 Mbit（二进制）。未知控制、有效输出未知、错序或探测未完成都不能通过。该结果是有限激励下的见证，不是吞吐、CDC 安全性或所有可能输入的形式证明。另用独立向量检查停钟、同时沿、复位取消和长时间阻塞。

## 支持哪些生成方案

| 端口与复位 | `choice` | 引入的结构 |
| --- | --- | --- |
| 同钟同宽，允许零延迟且容量下限为 0 | `direct` | 一组 `connect`，不增加状态 |
| 同钟同宽，`sync` | `pipeline`、`fifo` | 无暂停的弹性流水或按深度配置的队列。若最短延迟大于 1 且最长延迟小于容量要求，再试 `fifo_pipeline`，多出的弹性级补足延迟 |
| 双钟同宽，`async_sync` | `crossing` | [异步 FIFO](stage-140-stream.md)，深度选择不小于容量要求且至少为 2 的最小二次幂 |
| 同钟整倍宽，`async_sync` | `gather`、`scatter` | 整组收发，出口打包或入口解包 |
| 双钟整倍宽，`async_sync` | `gather_crossing`、`crossing_scatter` | 先变宽再跨域，或先跨域再变窄；跨域传完整一组 |

生成器针对无符号位串使用[公开源码组件](../stdlib/README.md)，不向硬件 IR 注入特殊节点。跨域候选的 FIFO 深度按输入容量换算为完整组，再向上取二次幂，至少为 2；两端转换器还会保留分组状态。没有定义非整倍宽、尾包填充和任意复位转换策略，需由工程明确处理。已有手写方案可以单独用 `check`。成本 `estimate` 取自同一次展开的[资源清单](stage-129.md)，含同步链、复位释放和存储位，是整个被查模块的声明量，不是综合单元数。对比两个选择时以 `xumi diff` 分开看逐拍、事务和实际综合成本。

## 复现旧问题与修复

- `0b0d7514` 登记[三份合同与流水反例](../experiments/stage150/README.md)。`3f2e46a8` 的旧接线检查在流水为 2 或 3 级时都通过九项。新合同以 3 为下限；N=2 时两个源字后阻塞，N=4 时首笔迟一拍，均定位 `pair.a -> pair.x`。只交换正向数据或反向就绪时仍能定位第 9 行实参。
- `90459fdf` 接入探测与显式生成，`6e936d87` 补齐混合方案并避免内部名称遮盖用户引脚。[命令回归](../tests/wiring_stream.rs)覆盖八种选择和无解恢复。运行 `cargo test --locked --test wiring_cli --test wiring_stream`。
- [隔离复测](../experiments/stage150/README.md#隔离验收)在无 Python、无仓库挂载环境中检查三种基本适配、故障与撤回。8→24 和 24→8 同钟及双钟共四种转换各跑 208 个事件。六个字节 `6b 40 83 12 01 80` 组合成 `0x83406b`、`0x800112`，拆分后逐字节一致。

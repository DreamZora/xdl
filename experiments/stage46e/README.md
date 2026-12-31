# 46e　异步握手、载荷队列与复位后的启动等待

## 事前约定

新增试用逻辑库 `std.crossing`。使用公开的 `event_bridge`、`async_fifo` 及 `async_sync`，保留 [8c](../../docs/stage-8c.md) 的共享低有效异步断言、各域两级同步释放和同时沿旧值采样。两端均取上升沿。既有 `std.cdc.XLevelSync` 保持原样。

- `XEventBridge` 一笔在途，源端等待就绪、目的端等到握手才消耗。不能把脉冲电平当作可靠交付。
- `XAsyncFifo[W, D]` 有 D 个 W 位槽，D 至少 2 且为二次幂。满后须等对端空位跨回。读口无效数据为零。两种通道在启动时要看到对端完成本地复位释放。
- `XResetReady[N]` 本域复位释放后再等待 N 个有效沿，输出普通业务就绪位。不能用数据输出当作复位网，也不能替代时钟域的释放链。

在传感采集与灯组控制中比较库导入及各自的显式通道写法。前者事件和数据同向但独立，后者反向事件和正向数据独立。分别验证启动在源端或消费端生效。应用自行决定事件含义和载荷策略。独立判据用序号和已接受项的队列，不使用候选输出或格雷码。覆盖同时沿、非有效沿、停钟、复位打断释放、清空已可见和未交付内容、堵塞、回绕与排空。

从真实逻辑键编译，核对来源、实例、释放链和同步寄存器，分别检查解释器与四种输出综合前后。用类型正确的故障测首差，另保留不合法的域接线与深度反例。比较状态、队列存储和组合单元。若接线或输出不支持，保留最小失败配置和可用范围。数字仿真不能证明亚稳态、跨域路径时序或器件 RAM 的行为。

## 从仓库根复测

使用现有 release 或先执行 `cargo build --locked --release`。离线测试只需 Python 3.10+。完整对照还需 Icarus 和 Yosys，复测版本见[报告](../../docs/stage-46e.md)。

```sh
python3 -m unittest discover -s experiments/stage46e -t .
target/release/xumi experiments/stage46e/SensorHub.xum \
  --library std.crossing=stdlib/std/crossing.xum --emit netmap -o target/sensor-map.json
python3 -m experiments.stage46e --compiler target/release/xumi --jobs 2 \
  --json target/stage46e.json --compare
```

`--compare` 单列编译器摘要变化，逐项比较其余[归档](results.json)，包括工具版本、四路输出摘要、输入摘要、资源和诊断。不同工具链可先去掉该选项，仍会核对行为、结构与故障。用[独立日历](oracle.py)生成输入与预期，用[项目检查](project.py)核对实际绑定，用[硬件检查](hardware.py)核对存储、网表与同步链。每轮均在临时目录替换库实现、定位首差并还原，不会改动仓库中的库。

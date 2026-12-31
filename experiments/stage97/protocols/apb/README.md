# APB 从端的访问资格与副作用

对照 [ApbGpio](../../../../examples/mcu/ApbGpio.xum) 与 [ApbTimer](../../../../examples/mcu/ApbTimer.xum)（`cedfa971`）。保留解码、写掩码、周期、清除优先级与高有效同步复位。增加目标侧等待输入，检查读数据快照在完成沿前有效。库只适配 APB 从端响应和本地读写使能，不为地址表、等待周期或复位策略作决定。

显式传入 `--library-root experiments/stage97/protocols/apb/lib`，用 `import io.apb` 引用 `apb.endpoint[W = 32]`。数据线 `read_data`、`prdata` 宽 W，其余为 bit。W 是正整数。组合适配，无存储。上层复位须优先于读写使能，同一传输在 setup、access 等待期间保持请求不变，完成后退回 setup 或空闲。调用方保证不把本拍使能组合反馈给 ready_in、fault 或 read_data。

| 场景 | 预期 |
| --- | --- |
| 所有输入 | pready 始终跟随 ready_in |
| 未选、setup 或等待 | pslverr、read_fire、write_fire、prdata 全零 |
| psel、penable、ready_in 均为 1，fault=1 | pslverr=1，无读写，数据零 |
| 同上但 fault=0 | pwrite 选通一个使能。读返回 read_data，写返回零 |

先穷举控制组合，再用两个真实调用方把每笔请求拆成 setup、若干等待和完成，独立模型逐沿检查。用零等待与原外设互验，保留写入、故障、背压期间副作用、复位取消和连续传输。两个库修订应在相同接口上给出相同结果，错把 setup 或等待当完成必须被发现，撤回后核对来源和结果。解释器、双 RTL 和两级 RTLIL 用同批向量，记录通用综合单元。

## 直接使用

```sh
d=experiments/stage97/protocols/apb
target/release/xumi "$d/gpio_target.xum" --library-root "$d/lib" --sim "$d/gpio.jsonl"
target/release/xumi "$d/lib/io/endpoint.xum" --sim "$d/probe.jsonl"
```

[GPIO 写入](gpio_target.xum)在第 2 拍准备，第 3 拍因未就绪等待，第 4 拍上升沿后才变为 `0xCAFEBABE`。[定时器](timer_target.xum)遇到总线等待仍计时。换用 `--library-root "$d/v2"` 可从实例读到 `completed`，包括错误传输。不要同时传两个根。

[复测](../../../../docs/stage-97-protocols-apb.md)从根目录运行 `python3 -m experiments.stage97.protocols.apb`。

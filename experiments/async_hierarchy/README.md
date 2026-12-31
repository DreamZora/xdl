# N1b.1 同钟父子异步复位

[Pipeline](../../examples/async_hierarchy/Pipeline.xum) 的前两级共享 [Stage](../../examples/async_hierarchy/Stage.xum) 定义，寄存器各自独立。末级在父模块中。父子时钟和复位各用不同的端口名，实际连到同一对输入。有效沿且 `run=1` 时，前级采样输入，后两级同时采样各自的前级旧值。复位覆盖使能，三个 2 位输出立即恢复到 `0、0、3`。

## 从仓库根复测

先用 Python 3.10+ 标准库检查手写向量、短测对应关系、错接和故障检查器。构建后可以直接重放[前 14 个事件](../../examples/async_hierarchy/short.jsonl)。

```sh
python3 -m unittest discover -s experiments/async_hierarchy -t .
cargo build --release --locked
target/release/xumi examples/async_hierarchy/Pipeline.xum \
  --lib examples/async_hierarchy/Stage.xum --events examples/async_hierarchy/short.jsonl
```

完整复测还需要 Icarus Verilog、vvp 和 Yosys。`--json` 可省略，成功后记录编译器摘要、工具版本、四种产物摘要与故障首差。

```sh
python3 -m experiments.async_hierarchy --compiler target/release/xumi --json target/n1b1.json
```

## 判断依据

[独立重放程序](./__main__.py)手写 28 行输入和输出预期。样例为上升沿、低有效。派生三种配置时只改父子域的边沿和极性，并反转相应的输入引脚。所有配置保持相同的输出预期。

- 首行建立时钟基线，三个输出均未知。第 2 个事件无沿断言复位，第 3 个事件释放，至第 4 个事件才开始移位。
- 第 8 个事件观察到三个输出 `3、2、1`，第 9～10 个事件暂停并保持。第 11～12 个事件保持时钟电平，断言再释放，三个输出须立即恢复并保持复位值。第 14 个事件重新采样。
- 第 16 个事件在有效沿同时断言复位。保持复位跨过下一个有效沿，再释放。第 21 个事件停顿，第 23 个事件重启。
- 第 25～28 个事件关闭使能，断言复位、跨过有效沿并释放，检查暂停不能屏蔽复位。

每个配置运行一次事件解释器并核对全部输出和检查数。SystemVerilog 和 Verilog-2001 分别按本语言模式解析，直接运行原始文件。字级与门级 RTLIL 用 Yosys 读回并写出用于重放的 Verilog。四种输出另经 `synth -noabc` 再运行。四种产物都在综合前后分别检查实例接线、触发器极性、复位值和输出状态。硬件测试台一次更新全部引脚，等非阻塞赋值稳定后采样。

上升沿低有效配置另验两次故障。第二级绕过第一级时，第 4 个事件 `second` 预期 0，实际 1。去掉输入端整个沿间复位脉冲时，第 11 个事件 `first` 预期 0，实际 3。两项都要在解释器和四种产物的综合前后命中同一首差。父子时钟错接、边沿不合须报 `E_CLOCK`，复位错接、极性或方式不合须报 `E_RESET`，定位到父模块的连接和具体子端口。

本组只覆盖同钟、同沿、同一根异步复位直接连接的逻辑行为。不同域的释放、物理恢复时间与移除时间检查另行验收。

## 连续编辑与重放

Linux 下运行以下命令。`--rounds 2` 只用于冒烟。正式结果用默认 101 轮。

```sh
python3 -m experiments.async_hierarchy.edits --compiler target/release/xumi --json target/n1b1-edits.json
```

[编辑脚本](edits.py)预热一次 V1 进程。每轮依次做原样检查、重放、两个实例共用的子定义复位值从 0 改为 1、只把子模块换成同步复位、修复方式、恢复原值。每一步都另起干净进程，逐轮交换两个进程的先后次序。核对每个观察点和检查数、两端诊断坐标、重建集合与计划复用。修改子定义须重建 Stage 和 Pipeline，方式不匹配必须失败，修复后复用上次成功的计划。常驻进程仍须从未知状态重新开始。

计时从文件落盘后开始，包含请求、检查和读取解析完整响应，冷路径另含启动。事件请求包含 28 个事件的重放与预期检查。外部差分、清理进程及 EDA 工具不计时。输出逐轮纳秒值及各组中位数和 P95。

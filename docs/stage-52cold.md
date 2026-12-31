# 52cold　定位 HX1K 输出引脚的初始未知值

> [53a](stage-53io.md)补测了原模型在两种仿真语言模式下的差别。兼容 Verilog-2005 的六份网表已从首拍匹配，下面保留原 SystemVerilog 模式下的诊断。

**在 Icarus 12.0 中，只改变 `SB_IO` 输出选择过程的初始调度，就消除了六份布线网表的全部冷启动差异。** 两组轨迹共 166,368 拍、332,724 次双字观察。原模型仍失败，完整复现 [39b](stage-39b.md) 和 [52R](stage-52ram.md) 的原始轨迹摘要。对照结果只解释该模型和仿真器组合，不改变器件包、默认输出或先前结论。

## 最小复现

实际的 32 个输出脚均使用 `PIN_TYPE=6'b011001`，选择 `D_OUT_0` 经 `dout` 驱动封装脚。对照 [Yosys 0.52 的 SB_IO 实现](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/cells_sim.v#L75-L87)，实验将整库按字节复制两份，只在第二份副本的 `SB_IO` 模块内修改第 75 行。`always_comb` 会在仿真开始时求值。选择条件、赋值、时钟、输入过程和 RAM 模型均保持原样。[生成与校验](../experiments/stage52cold/__init__.py)同时检查两份 SHA-256、变化行号和唯一匹配位置。

```diff
-	always @* begin
+	always_comb begin
```

- 原始 `cells_sim.v` 为 `b5b2bcd86c0d6eea269015aaebff1d5fb66e7ec3f7eded0bde07406e5ac99527`。
- 对照副本为 `bd89507cf7dd1c25a3d490d846c3dab36ea6d63e8a33e72ffbe59598897ab0e4`。

[单脚测试台](../experiments/stage52cold/Pin.sv)在声明时令输入为 0。第一次观察在 1 ns，10 ns 再次写入相同值，20 ns 才发生首次翻转。

| 观察时刻 ns | 输入 | 原模型 `dout` / 引脚 | 对照 `dout` / 引脚 |
| ---: | --- | --- | --- |
| 1、11 | 0 | X / X | 0 / 0 |
| 21 | 1 | 1 / 1 | 1 / 1 |
| 31 | 0 | 0 / 0 | 0 / 0 |
| 41 | X | X / X | X / X |
| 51 | Z | Z / Z | Z / Z |
| 61 | 0 | 0 / 0 | 0 / 0 |

输入初值确定时，原组合过程在首次变化前没有更新输出。主动输入的 X、Z 在两版中都如实传播。

## 六份电路的冷启动

[驱动](../experiments/stage52cold/__main__.py)从每份 `routed.json` 重新导出、核对 `routed.v`，检查所有输出脚模式、测试台、激励和展开后的实际单元。两版都从同一复位输入启动，完整执行原始测试台，包括第 1 拍沿后。全程没有预热、强制引脚、替换 X 或跳过故障窗口。深度 256、512 各三种写法，计数按设计与轨迹各计一次。

| 轨迹 | 六份合计拍数 | 双字观察数 | 原模型每份异常位样本 | 最后差异 | 对照每份异常位样本 |
| --- | ---: | ---: | ---: | --- | ---: |
| 39b 基础 | 13,848 | 27,690 | 94 | 第 6 拍沿前 | 0 |
| 52R 逐位更新 | 152,520 | 305,034 | 822 | 第 78 拍沿前 | 0 |

所有首差都在第 1 拍沿后，`q` 正确清零，`delayed` 原模型为 16 个 X，对照为 16 个零。每个异常位均在对应 `delayed` 首次变成 1 前，之后没有漏检或新差异。按位 0 到 15 的首次为 1 的拍号如下。

- 基础为 `3 5 5 4 3 5 4 3 6 3 5 3 3 4 3 4`。
- 逐位更新为 `6 78 3 3 3 6 3 76 3 3 78 76 6 3 3 77`。

第 `k` 拍沿后首次拉高的位，在此前恰有 `2 × (k − 1)` 个观察点。独立预期逐位求和得到 94 与 822。长轨迹在地址 13 停留更久，使部分初始零持续到更晚。

六份另跑写错误。保留正确预期，故意把第 5 拍全写数据从 `1231` 改为 `1230`。对照的比较器均在该拍沿后拒绝 `q`，第 6 拍沿后 `delayed` 也错误。每份 4 个异常位样本。该结果仅用于验证判错，未并入正常轨迹。

[机器归档](../experiments/stage52cold/results.json)保留原始与对照的逐路摘要、首末差异、唯一补丁和故障。复跑的报告逐字节一致。这里只评价测试过的单端输出模式，不推及 DDR、三态使能、其他仿真器、硅片上电或时序签核。

## 从仓库根复现

离线核对用 Python 3.11+。最小探针额外需要 Icarus 12.0 和原始 Yosys 0.52 文件。每次使用新目录。

```sh
python3 -m unittest discover -s experiments/stage52cold -t .
python3 -m experiments.stage52cold --model "${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v" --out target/cold-pin
```

全量对照先按 [52R 重建命令](../experiments/stage52ram/README.md#从仓库根复现)生成可信的 `"$p/rebuild"`，复用相同环境。以下命令会先复现单脚行为，再执行两版全量仿真。

```sh
python3 -m experiments.stage52cold --build "$p/rebuild" --out "$p/cold" --jobs 6 --compare
```

查看 `model.diff`、`pin.json` 和 `results.json`。每个设计目录的 `base` 与 `extra` 内分别保留 `original/routed.log` 和 `control/routed.log`，另有 `fault/control/routed.log`。临时工具目录中的模型文件不会写回安装位置。

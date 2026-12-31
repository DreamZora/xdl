# 8 位采集、16 位回放：两路时钟如何落到一块 RAM

[采集缓冲](../dual_capture.xum)把相邻两个字节并成一行。写端地址最低位选择半字，逐位掩码只开放选中半字；读端一次读出整行，偶地址在低位。两路独立上升沿，读口停用时保持，复位清读结果且不清存储。需要跨时钟传递“哪一行已经可读”时，另行交接所有权。禁止同一行的读写窗口相交，仿真只能检查同时沿。

默认参数 `W=8, D=256`。在 iCE40 HX8K-CT256 上，[四种输出的实测](results.json)如下。先按 Verilog 2005、SystemVerilog 2012 分别解析，两个网表由 Yosys 转为可重放的 Verilog。每种输出都比较映射前和映射后的引脚行为。

| 输入 | LUT4 | FF | 硬 RAM | 布线与位流 |
| --- | ---: | ---: | ---: | --- |
| Verilog、SystemVerilog（各） | 36 | 1 | 1 | 未执行 |
| 字级 RTLIL | 36 | 1 | 1 | 39 LC、55 个 I/O、2 个全局缓冲，RAM 在 X8/Y27，位流回放通过 |
| 直接门图 | 8,056 | 4,112 | 0 | 需要 12,154 / 7,680 LC，放置失败 |

混宽来自外围接线，物理块的读写模式均为 256×16。固定 25 MHz、种子 41、heap、router1。nextpnr 无内部同域路径，未报 Fmax；只报输入到读域 3.328 ns、输入到写域 6.235 ns、读域到输出 6.899 ns。未做板级 I/O、保持、异步碰撞窗口或实板签核。

## 怎样判定写入有效

- [参考模型](oracle.py)按独立字节保存 512 项。先停读钟写满，再停写钟逆序读出，接着逐位改两半字、停读保持、两个时钟同时访问不同行，最后再读遍全表。解释器检查 3,148 个事件。首次复位前原始输出全未知，器件模型为零；从首次读复位沿开始，各路逐项比较 3,147 个事件。
- [位流回读](pins.py)核对重新打包的字节、物理位置、模式、两路时钟和原语清单。用 Yosys 原始 `cells_sim.v` 重放，按位反序还原写数据和低有效掩码。1,041 次非空写都在接受的写沿落地，含 528 次部分写；同址零掩码的写时钟使能为 0。512 次同时有效读写均为异址。
- 1,044 次逻辑读对应 **1,046 次宏读**。另两次是读复位沿，`re=1` 仍使宏采样，外围逻辑将输出清零。读复位不能代替物理互斥。布线网表的 Icarus 警告将 `q` 视为双向，[测试台](bench.v)只读该脚。
- 将同址零掩码改成写一位，解释器在短序列第 4 个事件报 `E_RAM_COLLISION`（行地址 17）；恢复后整组通过。另在反解网表副本中将写钟错接为读钟，第一次回放读（事件 1,028）即读出 0，预期 0xEDB8。

## 从仓库根复测

用户可直接运行 `target/debug/xumi experiments/stage132/dual_capture.xum --emit rtlil`。以下是宿主验收，需要 Python 3.11+、Yosys 0.52、Icarus 12.0、nextpnr-ice40 0.9-3 及 IceStorm。重定位安装时将 `XUMI_ICE_ROOT` 指到含 `share/yosys` 的工具根并提供 bubblewrap。IceStorm 的 `icebox_vlog` 只用于此处外部位流交叉检查。

```sh
out=$(mktemp -d)
python3 -m experiments.stage132.device --compiler target/debug/xumi --out "$out/run"
diff -u experiments/stage132/device/results.json "$out/run/results.json"
```

`$out/run/chip.v.trace` 逐事件列出序号、输出、WCLK、WE、WCLKE、WADDR、WDATA、MASK、RCLK、RE、RCLKE、RADDR。上升沿使用前一行已稳定的输入。原始负例见 `fault.jsonl`、`fault.log` 及 `fault.v.trace`。

# 176 · 从应读的温度追到实际接入的电压

公开回归，基线 `2006bbf611ee7723cc9726d88fe56b2218eee9e78e02ef5fb9eb57fb9b7be6ef`。
使用[双探头工程](../../stage172/system/README.md)的当前模板、共享发送模块、手写回程和显式邮箱库。
[引脚预期](../../stage172/system/oracle.py)由独立日历生成，不读取待测设计。
[来源合同](../../stage172/system/probes.json)独立规定两个 16 位读数分别来自温度与电压。

- red 和 blue 各自从正确顶层开始，只向审阅提交交换两个输入的草稿。两个
  `burst` 实例仍能编译；指定 `sampler.heat.reading` 时必须显示 16 位读数和
  实际接线，原版为 `sampler.temp`，草稿为 `sampler.volts`。原文件不得变化。
- 两个配置都应因 `E_WIRING` 拒绝草稿，指出上述端点、期望和实际来源。
  仅看动态行为也须定位到第 34 个电平事件沿后的 `payload`：应为 16，
  实际为 201。单独运行错误设计须只返回前 33 个事件。
- 再提交正确来源，两个连接和整份日历都要通过。red 有 979 行带预期，
  blue 有 1,119 行带预期，首行只设初值。补读不得使失效的旧快照重新有效。

在 Linux 运行器的仓库根执行，宿主需要 Python 3.10+、bubblewrap、ldd。隔离区只挂载
候选程序、其运行库和测试输入。可追加 `--jit /path/to/kit/xumi` 核对静态 ORC 版：
审阅仍用解释器，另以显式 ORC 核对独立预期和错误前缀。

```sh
python3 -B -m experiments.stage176.probes /path/to/kit/xumi
```

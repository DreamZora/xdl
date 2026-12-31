# 给 RAM 扩容设置综合预算

[ram.toml](ram.toml) 允许最多 40 位逻辑存储和 40 位通用触发器，最长组合链比基线最多增加两级。从仓库根运行，用已构建的开发版 `xumi` 与显式选择的 Yosys：

```sh
xumi=target/release/xumi
yosys=$(command -v yosys)
ram=examples/storage/ram.xum
"$xumi" diff "$ram" "$ram" --synth sv --yosys "$yosys" --json \
  --budget experiments/stage129/ram.toml --old -P D=3 --new -P D=5
```

在 Yosys 0.52 下，返回 2。5×8 位存储刚好没有超限；加上 8 位读结果，综合后是 48 位触发器，组合链从 5 级延长到 8 级。末项改为 `D=4` 即可复测边界：40 位触发器、4 级，返回 0。这里比较的是 `synth -flatten -noabc` 后的通用单元，不代表器件 RAM 或物理延迟。

## 独立验收

开发端需 Linux、Python 3.11+、bubblewrap、readelf、ldd、Icarus Verilog、vvp 和 Yosys 0.52（`bin/yosys` 与 `share/yosys/techmap.v` 在同一安装前缀下）。从仓库根运行：

```sh
python3 -B -m experiments.stage129.check target/release/xumi "$(command -v yosys)"
```

[验收器](check.py) 在宿主机准备[多站发布](../stage113/hold/station/)、[地址选择](../stage113/synth/address/)和[读旧值 RAM](../../examples/storage/ram.xum) 的输入。每个 `xumi` 命令在独立挂载、断网、清空环境的命名空间运行，只读挂入程序、运行库和临时工程。仅请求综合时挂入 Yosys 和通用映射文件。没有仓库、Python 或脚本代理。

- 宿主机用同一版 Yosys 从独立导出的 SV 重新综合，按[网表驱动关系](../stage13/hardware.py)计算触发器位数、组合单元和级数。用[历史采样](../stage113/hold/oracle.py)及[整数、数组模型](../stage113/synth/oracle.py)同时核对解释器、SV 和这次独立综合的 Verilog。
- 三站改接后，声明仍为 16 位。另跑保层综合，顶层本地 1 位，三个子实例各 5 位。展平综合合并同源状态，只剩 11 位触发器。地址选择增加异或零后，逻辑运算数 2→3，综合仍为 12 个组合单元、5 级，穷举 1,024 组。
- 两档 RAM 报告核对四种输出：SV、Verilog、字级 RTLIL 均推断 1 读 1 写，直接门级已展开。扩容 3→5 时，四路均增加 16 位触发器，前三路多 43 个组合单元，直接门级多 48 个。
- 区分预算超限、缺工具、综合范围不同、无测量或缺比较基线。更换参数后旧映射和旧报告都须拒绝；恢复原参数后核验通过。
- [轮询发送工程](../stage14/xumi.toml)先检查依赖锁和 35 拍声明测试，再核对 70 位状态。仅给依赖加注释也会触发过期锁，恢复输入后报告复原。

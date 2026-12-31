# 具名 RAM：只改符号位的库位更新

在仓库根用带 [存储端口核对](../../../docs/stage-132.md) 的开发版运行，两个命令都只需 `xumi`：

```sh
d=experiments/stage132/inventory
x=target/release/xumi
"$x" memory "$d/inventory.xum" --check "$d/contract.json"
"$x" "$d/inventory.xum" --sim "$d/short.jsonl"
```

[题面](task.md)与[独立字段判据](oracle.py)先于候选冻结。[具名版](inventory.xum)从输入到 RAM、读结果和输出都保留 `Location`，比[位串版](packed.xum)少一次打包和三处字段拆位。第 8 拍只将掩码第 5 位置一，原字 705 变为 737，`offset` 由 +1 变为 −31，`blocked` 随即置一。第 10 拍同步复位清读结果，第 11 拍必须仍读出 737。

## 宿主复测

Linux、Python 3.11+、bubblewrap、Icarus 12.0、Yosys 0.52、nextpnr-ice40 0.9-3。将工具加入 `PATH`；非系统安装时设置 `XUMI_ICE_ROOT` 为含 `share/yosys/ice40/cells_sim.v` 的安装根。Python 只在宿主提供判据、驱动外部工具与检查隔离环境。

```sh
python3 -m experiments.stage132.inventory "$x" > target/inventory.json
diff -u "$d/results.json" target/inventory.json
```

[结果](results.json)包含最小电路、两种公开用途和两档库存，另按[原验收](../hold/README.md)重放配额表的两份独立首稿。对每个正常电路，比较解释器逐事件输出及 SV、Verilog、字级 RTLIL、通用门图综合前后结果。另对库存和配额表做 HX8K-CT256 映射网表数字回放。常驻执行 `D=5 → 5 → 8 → 5` 始终使用同一份 14 拍输入，地址 7 变为有效时末拍必须报错，撤回后恢复。

另在 Linux 上自选测量冷、热路径：

```sh
python3 -m experiments.stage132.inventory.measure "$x" target/inventory-samples.json
```

[冻结版样本](samples.json)按新进程和常驻改参分别记录两写法的纳秒值，每列从第 1 对开始，D=5、8 交替。两档各用自己的 14 拍预期，不同于上面的错误注入。参见[结果与限度](../../../docs/stage-132-inventory.md)。

# 154：双时钟下的查表乘积

基线 `18f0c1b2`。原 `xumi coverage` 只检查一个顶层输出对应的末级捕获脚，不能保证同一实现中的 RAM、乘法器和跨域首级都被覆盖。本题以一个新目标包显式选择 UP5K-SG48、真实器件模型和带组合乘法时序的布线工具，不修改厂家模型或安装目录。

## 预先登记的判据

- 同一设计两个主钟、同步高复位。主域按使能推进 256 行系数表，读旧与写入可同拍；取读出字的两半做无符号全积。另一个域只观察经两级同步的稳定状态。按引脚更新独立字典、乘积历史和两级旧值，覆盖停钟、同时采样、收尾、复位及全部初始化地址。综合映射及每个种子的布线网表各自对照完整轨迹。
- 固定种子 1、7、41；必须真正映射一个硬 RAM 和一个组合硬乘法。逐组检查核心端点的实际时钟、引脚、可执行模型、路径和 Xumi 来源。时钟域之间不借用同域建立时间；建立、保持与 I/O 证据按工具和适用对象分开报告。
- 删除已测引脚、去掉乘法时序弧、调换有效数据脚或引入黑盒应拒绝，不靠器件名推断正确。修复后重建，保留第一次差异。第三方工具只由显式包指定调用。

## 用一个任务交付网表、位流与逐沿验证

使用 Linux x86-64、单个 `xumi`、Yosys 0.52 及相邻的 yosys-abc、Icarus/vvp 12、IceStorm 的 icepack 和[带 UP5K 组合乘法时序弧的 nextpnr 0.9](../stage53db/README.md)。`XUMI_ICE_ROOT` 指向此次 Yosys 安装前缀；原始模型和 nextpnr 外置数据库分别在 `share/yosys/ice40`、`share/nextpnr/ice40` 下。需要可信输入和工具，先审阅[任务清单](../../extensions/ice40/telemetry_native/package.toml)和[测试台](bench.v)，再给 `--trust`。

在仓库根用 Bash 运行。也可将整个扩展目录复制到工程内并改 `pkg`，前三个输入文件分别是[电路](lookup.xum)、独立测试台与[镜像](../stage36a/data.hex)。

```bash
x=target/release/xumi
pnr=$PWD/.tools/nextpnr-up5k-0.9/bin/nextpnr-ice40
pkg=extensions/ice40/telemetry_native
models=$XUMI_ICE_ROOT/share/yosys/ice40
work=$(mktemp -d)
cmd=("$x" extensions --extension "$pkg")
"${cmd[@]}" --write-lock "$work/lookup.lock"
cmd+=(--locked "$work/lookup.lock" --run ice40.telemetry:route --trust
      --input source=experiments/stage154/lookup.xum
      --input bench=experiments/stage154/bench.v
      --input image=experiments/stage36a/data.hex --input "model=$models/cells_sim.v"
      --tool "nextpnr=$pnr" --tool "icepack=$(command -v icepack)"
      --tool "yosys=$(command -v yosys)" --tool "abc=$(command -v yosys-abc)"
      --tool "iverilog=$(command -v iverilog)" --tool "vvp=$(command -v vvp)")
for seed in 1 7 41; do
    "${cmd[@]}" --param "seed=$seed" --out "$work/$seed"
    "$x" coverage "$pkg/coverage.toml" --receipt "$work/$seed/task.json" \
        --model-root "$models" --elaborate --iverilog "$(command -v iverilog)" \
        --yosys "$(command -v yosys)"
done
"${cmd[@]}" --param seed=41 --out "$work/41" --check
```

`mapped.log` 和 `packed.log` 各应出现 `PASS samples=2399 writes=121`。综合和布线可能成功而没有相应时序弧，因此还必须读第二条命令的 `timing.joint` 与 `selected_checks_passed`。详见[口径和结果](../../docs/stage-154.md)。需要不同端口或时钟时，改工程的合同、测试台和任务，再重新制锁。

## 隔离复测

宿主额外需要 Python 3.10+、bubblewrap 和 ldd。只将指定程序、工具、运行库和输入挂载到隔离目录；任务本身不调用 Python。以下命令用上节变量，普通版运行一次，带静态 ORC 的程序可追加 `--static-orc` 一并对照两个引擎。

```bash
python3 -m experiments.stage154.check "$x" "$pnr" "$XUMI_ICE_ROOT"
bash experiments/stage154/banks/recheck.sh "$x" "$pnr"
bash experiments/stage154/sta/recheck.sh "$x"
```

[主检查器](check.py)先从输入计算 1,600 个事件的预期，再分别运行三个种子及故障。原始凭据不接受被替换的文件；为单测语义而构造的故障副本同步改动绑定信息，验证漏弧、错线和模型黑盒不会获准。失败后恢复原件、重新检查并重建。第二、三条对应[第 153 阶段的两银行工程](banks/README.md)和[三工艺角双主钟](sta/README.md)。后者要求 `XUMI_LIBERTY`、OpenSTA 和所列依赖。

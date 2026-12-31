# R6c.2　单笔复制引擎故障首差

[变异表](__init__.py)（`9e03327`）给出 20 个独立的 Xumi 单点替换。其中 [DmaPlan](../../../examples/dma/DmaPlan.xum) 6 个，[DmaCopy](../../../examples/dma/DmaCopy.xum) 14 个。另对原始电路漏送一次在途复位。所有变异都在临时目录运行，仓库中的设计和[判据](../single/README.md)不变。

[复测程序](__main__.py)（`0fe3837`）先跑原始工程 4,811 拍，对照[单笔引擎归档](../single/results.json)的源文件、向量和四种输出摘要。前 4,726 拍是正常握手下的任务、错误应答和复位，后 85 拍为违规对端测试。每次变异从第一次复位开始，逐拍重放到指定的首差拍。预期前缀必须全部通过，最后一拍必须在指定相位、引脚和数值上失败。预期首差缺失、提前出现或不同都判失败。各变异只核实到首差，之后的物理写入和最终镜像没有重建。

[结果](results.json)（`f8aa621`）使用 XDL 0.6.0、Yosys 0.52、Icarus 12.0。原始版本通过，全部 21 个反例在解释器、LLVM ORC、SystemVerilog、Verilog-2001、字级 RTLIL 和直接门级上命中预期首差。四种硬件输出均在综合前后回放，共十条路径。

## 定位

下表为全局拍号，第一拍为同步复位。所有首差均在沿后。注错位置中 P 指 `DmaCopy.plan` 对应的 DmaPlan 源文件，C 指 DmaCopy。引擎诊断位置指顶层输出驱动，归档还保留列号、实例路径、组内拍号和变异后源摘要。

| 注错 | 拍号 | 首差引脚 | 期望 → 实际 | 注错行 → 诊断行 |
| --- | ---: | --- | --- | --- |
| 复位就报告成功 | 1 | done | 0 → 1 | C21 → 83 |
| 忙时接受启动 | 4 | error | 0 → 1 | C39 → 84 |
| 等待 B 即报中断 | 11 | irq | 0 → 1 | C85 → 85 |
| 成功未确认就重启 | 14 | busy | 0 → 1 | C39 → 82 |
| 取消四拍上限 | 26 | arlen | 3 → 1 | P19 → 89 |
| 三字节尾拍多写一个字节 | 40 | wstrb | 7 → 15 | P27 → 101 |
| 忽略源端页尾 | 48 | arlen | 0 → 3 | P17 → 89 |
| W 握手释放未接受的 AW | 51 | awvalid | 1 → 0 | C57 → 93 |
| 忽略目的页尾 | 97 | arlen | 1 → 3 | P17 → 89 |
| AW 握手推进受阻的 W | 101 | wdata | 0xf3aa6118 → 0x17ce853c | C55 → 100 |
| 允许源和目的重叠 | 288 | busy | 0 → 1 | P23 → 82 |
| B 尚未返回就停止等待 | 638 | busy | 1 → 0 | C78 → 82 |
| 首个错误 R 拍即停止排空 | 870 | busy | 1 → 0 | C52 → 82 |
| 遗漏前面读拍的错误 | 873 | busy | 0 → 1 | C53 → 82 |
| 遗漏最后读拍的错误 | 933 | busy | 0 → 1 | C53 → 82 |
| 吞掉中段写错 | 992 | busy | 0 → 1 | C45 → 82 |
| 最终 B 同拍漏送复位 | 1,933 | done | 0 → 1 | 外部 rst → 83 |
| 拒绝合法 4,096 字节长度 | 2,153 | busy | 1 → 0 | P22 → 82 |
| 忽略错误 RID | 4,733 | busy | 0 → 1 | C51 → 82 |
| 忽略错误 BID | 4,758 | busy | 0 → 1 | C45 → 82 |
| 忽略提前 RLAST | 4,778 | busy | 0 → 1 | C51 → 82 |

- **双侧页尾。** 第 48 拍源距页尾 4 字节，第 97 拍目的距页尾 8 字节。两次读写必须共同拆分，所以目的限制也先在 ARLEN 暴露。两处故障在父实例同一行报错，要回看第 43 行的计划实例及两端地址才能区分。
- **读错误排空。** 第 870 拍收到四拍突发的首个错误，仍要接到第 873 拍。立即中断和丢失旧错误导致相反的 busy 首差。第 933 拍另测仅末拍错误。最后三组违规对端用例检验防御性检测，不能据此推断缺失应答时可恢复。
- **复位与写完成。** 第 1,933 拍同时有 BVALID、BREADY 和复位。仅把该次输入的 rst 改为零，保留原预期，完成信号随即错误置位。该例的硬件输出与原始版本摘要一致，与第 1 拍直接修改寄存器复位值的故障分开计数。

## 复测

从仓库根执行。离线单测仅需 Python 3.10+ 标准库。短测重放解释器并跳过映射和综合。全量另需 Yosys、Icarus 和 vvp，显式 ORC 需 LLVM 21。省略 `--orc` 不运行 JIT，`--jobs` 默认为 1。不同工具构建的程序摘要与通用单元计数可能不同。

```sh
python3 -m unittest discover -s experiments/r6c/faults -t .
cargo build --release --locked --bin xumi
python3 -m experiments.r6c.faults --quick
cargo build --release --locked --bin xumi --features llvm-orc --target-dir target/8b-orc
python3 -m experiments.r6c.faults --orc target/8b-orc/release/xumi --jobs 3 --json target/r6c-faults.json
diff -u experiments/r6c/faults/results.json target/r6c-faults.json
```

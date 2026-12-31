# 30b 最低置位选择器对照登记

基线 `0c6e7f3`，编译器 SHA-256 以 `5315edc0` 开头。重放 [22 阶段](../../docs/stage-22.md) 的 MaskedPick，固定 `std.bits` 声明、调用者、掩码合并和端口。只在隔离目录里替换同名 XFirstOne。旧版通过减一清最低置位。候选试并行前缀和树形合并。所有实现必须是普通组合 Xumi。不变更编译器或既有库。

- 固定 W 为 1、2、3、8、17、32、64、65、97、128。原参数接口不变，若试验候选只支持有限范围，须显式检查越界，另计生成步骤和能力收缩。拒绝将较窄实现直接替代无此限制的原件。
- 逐位参考从低到高扫描，穷举前三个宽度的所有输入，另用单置位、越组相邻、两端、中间空组、全置位和固定种子。复核四个输出、无时钟、零状态和组合延迟。故障保留多个候选，在合并结果为 3 时应选择 1 而实际 3。另用独立 Verilog 扫描规则和 Yosys SAT 检查所有二态引脚，故障必须有反例。
- 对每个版本单独核对解释器和四格式综合前后轨迹。按 [F27](../../docs/language-feedback.md#f27-综合流程的可比性) 将调试导出放在独立进程。四种输出在正式流程中从新进程读入后执行相同的 `synth -flatten -noabc`。报告映射后的组合单元数、最长门级及状态。只在同一宽度、格式和流程下比较。
- 优先检查 W=65 门级直出 75 级及双 RTL 的 33 级能否重现。再比较 W≥32 全集的深度和单元数，保留小宽度反例。无状态、逐输出等价且没有功能性收缩是替换前提。深度和面积信号相反时列为可选取舍，不能据此承诺频率、器件面积或普遍提速。

## 复现

原登记 `1a98016`。从仓库根使用 Python 3.10+ 和已构建的 Rust 程序。离线单测核对[固定报告](results.json)与重新生成的源码、激励和对照。快速路径调用编译器，跳过硬件重放和 SAT。

```sh
python3 -m unittest discover -s experiments/stage30b -t .
cargo build --locked --release
python3 -m experiments.stage30b --compiler target/release/xumi --quick
```

完整执行另需 Yosys 与 Icarus Verilog。每项工作使用独立临时目录，默认串行。`--jobs` 只改变并发宽度。报告写入新文件，若工具版本不同请逐格式核查成本变化。

```sh
python3 -m experiments.stage30b --compiler target/release/xumi \
  --jobs 4 --json target/priority.json
```

单独检查同名候选时，使用不同目录。树形版本改宽须重新生成。也可在工程副本中保持 [bits.xum](../stdlib/std/bits.xum) 的相对目录，让它只加载一份 XFirstOne。

```sh
target/release/xumi experiments/stage30b/prefix/XFirstOne.xum -P W=65 --emit sv
mkdir -p target/priority-tree
python3 -m experiments.stage30b.tree 65 > target/priority-tree/XFirstOne.xum
target/release/xumi target/priority-tree/XFirstOne.xum -P W=65 --emit sv
```

[参数与激励](cases.py)沿用 22 阶段的种子 2201，再逐位加入唯一候选、相邻对和跨越到最高位的对。[树生成器](tree.py)只负责输出普通 Xumi。[检查程序](hardware.py)对每种格式在全新进程里综合、预导出和执行两次 SAT。预导出用来检查原始模块结构，并给两种 RTLIL 提供 Icarus 可读的仿真输入。[扫描参照](reference.v)独立检查所有输出。正常版本求无约束输入下的反例，故障版本限定为登记的故障输入。超时、工具报错或缺少明确结论会中止报告。见[逐宽度结果和选择建议](../../docs/stage-30b.md)。

## 第 78 阶段复测

原归档的离线检查继续使用 [RC1 的 XMaskMerge](../stage78mask/before/XMaskMerge.xum)。上述编译命令使用当前库。用静态 `xumi 1.0.0-rc.1` 和[修复后掩码](../stdlib/trial/XMaskMerge.xum)实跑 33 组，11,001 个正常样本、三个故障、264 次硬件回放和 264 次二态 SAT 均符合预期。完整 JSON 的 SHA-256 为 `677dde41f637180df8f739278db1583e7c20e0b10394c0f6f8cacfa5e2951388`。

对照[原始结果](results.json)，同宽、同实现、同格式的 132 对记录都增加 `4 × W` 个组合单元和一级深度。原选择器 65 位的双 RTL 和 RTLIL 为 34 级，gates 为 76 级。三个选择器之间的相对差异保持不变。二态 SAT 不能替代[未知位测试](../stage78mask/README.md)。

# 63h　同步复位接口预算的独立保留工程

按[第三轮](../../docs/circuit-validation.md#四轮验证与收录条件)登记故障记录和异域指示。工程以普通 Xumi 表达，接收端需要看到稳定的故障状态。比较目标包场景中的显式预算与冻结候选。验收包含顶层预算的精确值、绑定和位置、交付时的完整覆盖、物理路径、错误诊断、四种硬件输出与独立数字预期。功能、资源与器件时序分别判断。

候选实现冻结前，独立执行者在仓库外保留详细合同、独立模型、两份工程源文件、场景和约束。对六份材料依次用 GNU `sha256sum` 生成清单。清单本身的 SHA-256 为 `950905d3a76ac2d3ac32d45024c877b9e02fe02bef320618504a08ad0c621240`。采用协作信息隔离，无系统级保密保证。

冻结后公开材料，候选首稿在首次编译前另行提交。保留实际首次结果、未覆盖项和修正，不为本题调整语言后重复宣称首次通过。

## 解封与首次编译

预注册 `656843ce`。语言候选冻结于 `1831db4e`，配套扩展包 `ihp.sg13g2 1.2.0` 冻结于 `5117da4d`。在 `dc6f7479` 解封后核对了六份材料的[摘要](SHA256SUMS)。迁移只将 [fixture.toml](fixture.toml) 的复位到达时间移到 [resets.xumt](resets.xumt)，改以皮秒书写。[relation.toml](relation.toml) 继续给出时钟相位前提。首稿 `1abe383d` 的[第一次编译](first.json)在 `d7aa29e3` 归档，退出码为 0，无诊断。未调整候选或例题。

[故障锁存和异域指示](contract.md)把所有状态放在子模块 [Indicator](Indicator.xum) 内。[顶层](FaultLog.xum)仅转接和重命名时钟、复位与信号。主钟均为 80 MHz。硬件电平经过两级同步，短暂电平可能被漏采，工程不承诺无损事件传输。

| 顶层端口 | 子端口 | 预算范围（ns） | 复位有效电平 | 受控状态位 |
| --- | --- | --- | --- | ---: |
| clear_n | init_n | −1/40 至 3/8 | 低 | 1 |
| blank | clear | 1/8 至 1/4 | 高 | 2 |

## 两种声明的实测

- 仅交换同频主钟作为复位参考，原写法在目标任务报 `E_RESET`，指向子实例寄存器。候选在 L0 报 `E_TIMING_TARGET`，指向时序文件第 2 行第 35 列，给出正确参考沿。下界大于上界时，原写法报 `E_BUDGET` 并给出端口名。候选在第 2 行第 56 列报 `E_TIMING_VALUE`，给出两个精确值。
- 删除 blank 的预算后，候选 L0 列出此端口未约束。原写法在 L0 尚未加载场景，两根复位线均未约束。两者交付时均报 `E_BUDGET`。
- [逻辑回放](hardware.py)逐一核对 1,554 次事件后的全部输出，包括初始未知、时钟停止、同时采样和独立复位。两种写法的硬件 IR、双 RTL、字级和门级 RTLIL 输出及综合结果逐字节一致。四种输出综合前后均按[独立模型](oracle.py)对照，三位状态和两个组合单元。颠倒故障与撤销的优先级，在第 5 个事件检出，累计 201 个事件不符。改错检测复位极性，第 2 个事件出现未知值，累计 992 个事件不符。错误电路的四路行为对照解释器确认首差和整条轨迹。
- [器件时序与验收](results.json)中的时序任务按 10 对端点各查建立与保持，核对三个工艺角的 60 项路径时间、全部引脚预算、映射网表和交付重建。映射后有三位寄存器与六个组合单元。最差建立裕量 +11.426140 ns，最差保持裕量 +0.061616 ns。把 blank 上界改为 15 ns 后，恰好两级同步器各一项建立违例，三角共 6 项，其余 54 项未变。时序检查使用理想主钟，无布线寄生。此处数字轨迹使用通用输出，不计为 SG13G2 器件模型的数字验证。

## 复测

从仓库根使用 [61 的三个 Liberty 角和外部工具](../../docs/stage-61.md)。本轮用 `experimental-reset-budgets` 构建。比较时允许替换编译器，仍核对所有结果和扩展包身份。首次档案另行保留，重跑不计独立任务。

```sh
(cd experiments/stage63hold && sha256sum -c SHA256SUMS)
python3 -m unittest discover -s experiments/stage63hold -t .
work=$(mktemp -d)
cargo build --locked --release --bin xumi --features experimental-reset-budgets --target-dir "$work/bin"
python3 -m experiments.stage63hold --compiler "$work/bin/release/xumi" \
    --liberty "$XUMI_LIBERTY" --out "$work/results" --compare
```

# 101　从时钟意图到物理端点

固定输入为 [EventMeter](../../../examples/stage61/EventMeter.xum)、[Toggle](../../../examples/stage61/Toggle.xum) 和 [同步预算](../../../examples/stage63/budgets.xumt)。只选择 [SG13G2 1.3.0](../../../extensions/ihp/sg13g2_v13/package.toml) 及其三份固定 Liberty。使用同一份候选程序。各场景重新生成时序、映射和三角报告，不沿用旧输出。

- 双钟目标为 10 ns、20 ns，上升时刻 0 ns，下降时刻分别 5、10 ns。依次使用端口属性、模块内声明、独立文件、三者合并。用不同单位。内联两种仍从外部文件取得复位及接口预算。独立检查 L0 来源、归一化数值、实例绑定。三份声明必须导出两根主钟，不得增加启动或捕获端点。
- 先按[独立计数器方程](../../stage61inventory/test_inventory.py)求出 62 对实际端点，再按真实 Q 接线识别映射后状态。每角查 124 项，比较逐项时间、有效 SDC 和映射。每根同步复位驱动六位。审阅两条异步入口每角只许豁免四项，二级不可切。未声明同源时不得签收。仅收紧发送复位最晚到达或输出最早要求，逐项核对负裕量和无关路径。
- 逐一改变周期、相位、量纲、端口、复位归属和覆盖，拒绝重名旧报告。向真实 SDC 注入同数目错切、切掉非连接、细微转换变化。检查原始工具返回与适配器判断。另跑[常量与未用输入](../../stage69/README.md)保留首次复位前的未知状态。
- 异步释放独立重建[两个寄存器和门控](../../constraints/controls/)的 Verilog 和字级 RTLIL。核对每个引脚的恢复、移除、门控建立、保持和显式脉宽，漏切与工具未生效分开。单列器件弧和最小延迟的证据。无寄生参数时不外推布线后裕量。

## 复测

初版 [1.3.0](../../../extensions/ihp/sg13g2_v13/package.toml) 对 I/O 延迟和时钟沿只核对六位小数。实测四类不同的约束在此精度下看起来相同。复测保留旧包和锁，对照独立的 [1.3.1](../../../extensions/ihp/sg13g2_v131/package.toml)。两版均对同一组真实 OpenSTA 日志与回写文件运行校验。

从仓库根执行，使用 Python 3.11+ 和[三份固定 Liberty](../../sta_probe/ihp/README.md)。还需 Yosys 0.52、ABC、OpenSTA 2.0.17 和 Icarus 12.0。

```sh
source target/p38/env.sh
python3 -m unittest discover -s experiments/stage101/timing -t .
work=$(mktemp -d)
python3 -m experiments.stage101.timing --compiler target/release/xumi \
  --liberty "$XUMI_LIBERTY" --out "$work/sta"
```

[归档](../../../docs/measurements/stage-101/timing/sta.json)为各场景摘要。检查原始证据可打开 `$work/sta/merged/sta/report.json` 及同目录的 `*.sdc`、`*.log`。按 `$work/sta/changes/<变异名>/` 对照真实修改。器件侧由[逐脚试验](pins/README.md)另查。

# 双通道事件采集的时钟关系与逐脚复核

## 公开判据

两路独立请求经两级同步到采集域。接收方分别确认，每次实际交付后确认经两级同步返回；发送方在收到确认前不允许覆盖请求。双路同时就绪时必须能在一拍共同交付。复位同步且双侧一起启动。输入可在一域停钟时继续改变，直到两端都在复位有效期间采到稳定状态才开始业务。

- 每路独立记账，按经过两次采样后的可见性和沿前握手判断接受、交付。核对两条请求、两条确认、先后不对称和同拍新旧值，最后排空。漏确认或把两路接反必须报出首差。
- SG13G2 的三角 Liberty 均验证两种时钟假设：同相主钟完整检查，独立主钟仅豁免四条源寄存器至首级路径的 min、max。每角检查四条同步链的真实 Q/D 引脚、两侧同步复位和全部 I/O 约束，逐对检查建立与保持。
- 移除一条异步豁免后不能签核。把豁免移到第二级、遗漏一个复位预算或交换通道引脚都必须检出。收紧输出最小延迟和缩短周期要分别有真实负保持、负建立裕量。撤回后用原输入重建一致报告。

## 从仓库根运行

先取可信的 [SG13G2 三角 Liberty](../../sta_probe/ihp/README.md#复现)，令 `XUMI_LIBERTY` 指向三个 `sg13g2_stdcell_*.lib` 文件的目录。需要 Linux、Yosys 0.52、相邻的 ABC 和 OpenSTA 2.0.17。下面两条原生命令分别按共用相位参考和相互独立的主钟运行；两种假设应按具体工程选择，不能为得到正裕量随意替换。

```bash
x=target/release/xumi
d=experiments/stage154/sta
out=$(mktemp -d)
for mode in common independent; do
    "$x" timing "$d/two_lane.xum" --lib examples/stage61/Toggle.xum \
      --timing "$d/pins.xumt" --relation "$d/$mode.toml" \
      --target extensions/ihp/sg13g2_v131_native/target.toml \
      --liberty "$XUMI_LIBERTY" --yosys "$(command -v yosys)" \
      --abc "$(command -v yosys-abc)" --sta "$(command -v sta)" --out "$out/$mode"
done
```

检查 `report.json` 的 `views.<角名>.points` 和 `min.worst` / `max.worst`。最低裕量项的 `start_sources`、`end_sources` 给出源码文件、行列、实例及位。当前只有 [`independent.toml`](independent.toml) 列出的四条源到首级路径可以豁免；复位路径和第二级仍须计时。

[隔离复测](recheck.sh)另需 Python 3.10+ 标准库、Icarus/vvp 12、Bash、bubblewrap、jq、GNU coreutils、awk、sed、grep、ldd。省略第二个参数时只验默认解释器、硬件和 STA。复测将 `xumi` 与所需输入及工具挂载到无仓库、无 Python 的隔离环境；宿主生成独立事务预期、反例并检查软硬件结果。第二个程序须为[静态 ORC](../../../docs/stage-7d3.md#静态单文件构建)。

```bash
bash experiments/stage154/sta/recheck.sh "$x" target/static-orc/x86_64-unknown-linux-gnu/release/xumi
```

## 两类时钟假设下的结果

预登记 `5110c0e4`，电路与独立参考 `8785d66d`，以 `3f2e46a8` 普通与静态 ORC 解包程序运行。沿用 [Toggle](../../../examples/stage61/Toggle.xum) 的两级同步与确认，两个实例分别传递一次通知。[新顶层](two_lane.xum)在同拍交付两笔时将 `joined` 加一。输入请求只有在该路 `space` 为真且发送上升沿到达时才算接受。复位后，业务期不再单独复位任一端。

[独立端点表](endpoints.py)从寄存器方程推得 28 对输入到 D、42 对 Q 到 D、12 对 Q 到输出，其中同步复位占 16 对。分别检查 16 个触发器、14 个非时钟端口位、4 条双级链和所有 82 对的 min/max，不能仅按报告条数判断。下表均按快、典型、慢角列出，时间单位为 ns。

| 约束 | 每角实测 / 豁免 | 最差保持 | 最差建立 |
| --- | ---: | --- | --- |
| 8 ns / 12 ns，共用相位参考 | 164 / 0 | +0.152839 / +0.182349 / +0.223974 | +3.703091 / +3.546526 / +3.272190 |
| 同周期，独立相位 | 156 / 8 | +0.152839 / +0.182349 / +0.223974 | +7.462854 / +7.253175 / +6.920939 |

共用相位时最近的正跨钟间隔为 4 ns，最差建立项是 `left.req` 到 `left.xumi$arrived$meta`（[第 10 行](../../../examples/stage61/Toggle.xum#L10) → [第 18 行](../../../examples/stage61/Toggle.xum#L18)）。独立相位时这条路径豁免，最差建立变为 `right.req` 到 `space_b`；两种假设的最差保持都是 `emit_rst` 到 `left.confirmed`。两次映射的网表相同。移除右路确认的首级豁免后实测 158 项、豁免 6 项，时钟关系仍有一条未决，退出 3。误切第二级报 `E_WAIVER`，漏发射域复位预算报 `E_BUDGET`。缩短周期至 0.6 / 0.9 ns，建立违例为 2 / 37 / 56 项，慢角最差 −1.322676 ns；仅将 `pairs` 的输出最小延迟由 −0.01 改为 −1 ns，保持违例每角 4 项，快角最差 −0.812334 ns。恢复后两份报告均可重建核对。

**时序通过仍可能把请求送错。** 交换两个同域同宽的 `offer` 输入，所有角仍满足时序，但两条源到 D 的预期关联变成另外两条。[独立事务预期](reference.py)和[三角映射回放](replay.py)均在事件 20 发现 `space_a` 应为 0、实际为 1。将确认条件中的 `take` 取反，解释器在事件 14 发现 `valid_a` 应为 0、实际为 1。正常电路共 1,080 个事件、325 次同时沿，接受与交付均为 57 和 51 笔，同时交付 27 次。两种引擎、双 RTL 与两级 RTLIL 综合前后、三个工艺角 Liberty 导出的逻辑模型均逐事件符合预期，包括首次复位前的未知位。数字协议按独立停钟日历检查；理想主钟静态分析不含布线寄生、亚稳态或板级结论。

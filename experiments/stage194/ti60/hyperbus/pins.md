# Ti60F225C4：板载 x16 HyperRAM 的 22 条线

2027-01-02 UTC · 预登记起点 `310d2fcd` · [第 194 阶段](../../../../docs/roadmap.md#从算法改进到厂家对照) · [引脚与共享资源反例](../../../../docs/studies/pir-regressions.md)

**CK# 不能因为 CK 已经接好而省掉。** [LiteX-Boards #932](https://github.com/litex-hub/litex-boards/pull/932) 补上了原来没有驱动的 A7。[锁定平台 a32bc4da](https://github.com/litex-hub/litex-boards/blob/a32bc4da10e4eaf23ca2434d95d466533dfa0131/litex_boards/platforms/efinix_ti60_f225_dev_kit.py)的目标仍是 C3，只用其 HyperRAM 信号列表交叉核对接线，不执行其代码，也不引用其速度、相位或测试结果。[套件指南 v2.6 第 7 页](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=7)列出 C4 并提示供货速度级可能不同，同时支持单端和差分时钟。本次只验选定的 C4、差分时钟和固定 1.8 V 的 BANK2A、BANK2B。

## 独立预期

从[原理图 v1.4 第 11 页](https://www.efinixinc.com/docs/ti60f225-dev-board-schematics-v1.4.pdf#page=11)的 U14（W958D6NW）沿板上网络追到 U5F、U5G，再用[器件引脚表 v1.1](https://www.efinixinc.com/docs/ti60_pinout-v1.1.xlsx)的 F225 表确认实际 FPGA 球位、bank、时钟区及配置复用列。下面的球号属于 FPGA，不是 U14。DQ 和 RWDS 均低位在前。

| 线 | FPGA 球位 | bank / 时钟区 | 控制器方向 |
| --- | --- | --- | --- |
| CK、CK# | B7、A7 | 2A / T0 | 输出，P、N 互补 |
| CS#、RESET# | A8、D5 | 2A / T0 | 输出，低有效 |
| DQ0…7、RWDS0 | B6 C6 A5 A6 F7 F8 E7 D7、B8 | 2A / T0 | 双向 |
| DQ8…15、RWDS1 | B9 A9 F9 E9 C10 D10 A10 B10、C8 | 2B / T1 | 双向 |

- 共 22 个互不重叠的球位，T0 占 13 个，T1 占 9 个。B8、A8 同源于器件的 CLK4 正负位置，但在本工程中分别为 RWDS0 和 CS#，不能把它们当成第二组差分时钟。C10 给 DQ12 使用，另一个功能申请该球必须报冲突。
- 一次只改一项。C3、选 F256、同名球局部换包、改变电压或 I/O 标准、时钟改成单端、遗漏 CK#、交换时钟极性、交换片选与复位、少一根数据线或选通线、重复占球、同字节内调序、不同 bank 调序、反接两个选通、修改方向和额外占用分别拒绝。F256 的 B7 恰好还是 CK 正腿，但 A7 对应另一对的 CLK5 负腿，正确的 06 负腿已移至 C7。保持原 F225 正腿，单换负腿行也必须检出。
- 用同一组锁定资料恢复原稿，22 个实际绑定须全部恢复。工作簿或上游文件不可用则本组未通过。此处只验证数字连接合同；时钟区不能代替 C4 速度角、校准或电气签核。

## 在 Actions 核对板级合同

从仓库根在带 Python 3.11+、curl 的运行器执行。检查器只将公开资料当作输入；工作簿和上游平台文件均不落盘。原理图的端点已人工追线并转录为 [U14 角色](binding.py)，不从 [待核对的板级文件](board.toml)推导预期。

```sh
python3 -B -c 'import json; from experiments.stage194.ti60.hyperbus.binding import review; print(json.dumps(review(), indent=2))'
```

复用[封装读取器](../ballmap.py)的网格校验，随后查每个选中球的具体信号、bank、时钟区和配置功能。另一条路径从锁定版平台文件提取全部六组端口的 1.8 V 声明及每个球的排列。预期 `checked=22`、`restored=true`；首差按 `rejected` 中的字段记录。两对工作方式不同的输出须分别核对：B7/A7 是一对互补时钟，B8/A8 是两条独立信号。板上已有球的占用冲突在配置信息解释之前判错。

引脚表的 DDIO 列人工查阅为 Y。这个字段说明接口可选双沿功能；[Ti60 数据手册 v3.8 第 23–24 页](https://www.efinixinc.com/docs/titanium60-ds-v3.8.pdf#page=23)另述采样与输出时序。它不能证明实际设计已经占用两组 DDIO、选对 PLL 相位或者满足读写窗口。

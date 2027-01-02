# EG4：七稿都改对了，整片还缺什么？

2027-01-02 UTC · 基线 `310d2fcd` · Xumi [`d1bfd340`](https://github.com/DreamZora/xumi/actions/runs/53278589939) · [原七稿](../joint.md) · [上游风险](../../../../docs/studies/pir-regressions.md) · TD 2026.2_SP1，EG4S20NG88，NA。

## 预登记

1. 以扩展包同一份原生分频灯的七稿复查。把 936 个时钟、控制和逻辑字段、26 个寄存器取数、18 个焊盘位、1,947 个路由位追到各组原始声明和实际包。独立检查固定写入、表行、同址备选、开关字段、受控共享和可能未写的选择。声明意图与实际位值分别检查。改动量不得替代这 2,927 个位置逐一核对。
2. [Project Tang 的料号表](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L32-L45)给出的传输帧位数和数据库位数不同；全部 1,259 × 488 × 8 = 4,915,136 个**实发主帧负载位**均须纳入，不能先扣掉每帧 12 位再判相等。[#7](https://github.com/mmicko/prjtang/pull/7)与主线在头部校验和保留内容上有差异，不能用重编码作为独立证明。先按[独立读取器](../../td/frames.py)核对 TD 包括头、命令、帧、填充和两种文件校验的完整传输；另检查原生 EC 至主帧末尾投影，不为其补上 TD 的头尾或外围。
3. 对照 [`b7a7f439`](../evidence/b7a7f439/report.json) 的窗口与重载输入，七稿顺序为 base、zero、clock、both、one、single、restore。预期每稿在窗口内均无误，逐位变化集合必须相同，较首稿变位依次为 0、2、49、51、51、2、0。七份 TD 传输的窗口外位值应保持不变；将未归属的实发 1、未归属的实发 0、不同稿中发生变化的位置及其分布分别统计。**未归属的 0 不等于已经生成正确。**
4. 用[另存的 36 项 TD 样本](../../td/README.md)按序增加同源码换策略或种子的分频灯、手写灯、串口三组证据。首个同名默认布局与重载原件需先核对全部主帧。其余逐组统计窗口外首次观测到不同值的位置；按原灯位值区分由 0 变 1 或由 1 变 0。未改变的区域不能作为芯片默认，也不能把换设计后在相同地址的变化归因于原设计的具体开关。
5. [VPR genfasm 未使用字段可能不报警](https://docs.verilogtorouting.org/en/latest/utils/fasm/)，[FASM 的不写与清零也不能混为一谈](https://fasm.readthedocs.io/en/latest/specification/line.html)。删除低电平写位、把同值的地址移给另一组、引入同址相反写、遗漏可写表行、补入未归属的预置位或额外固定命令，都要在声明核对时拒绝。另在内存中模拟从 TD 复制一个未归属的 1 并修正帧校验；即使更接近原件也要拒绝。交换一处受检值、插入未归属变化、截断传输、换成完整 TD 文件均应检出。最后重读原始与撤回稿。
6. 只在获准的 TD 对照主机、CPU 3、断网隔离进程中只读核对已有原件。禁止挂载厂商程序、许可、设备或生成配置文件；公开结果限自编程序和合计数。已验证的窗口和实物可下载的整片文件分开判定。

## 只读复跑

在获准的 Linux 对照主机使用 Python 3.11+、bubblewrap 和已归档的 TD 对照输入。`ARCHIVE` 为主树的 `.archives/through197`。不挂载厂商软件、安装或许可，不接触硬件。只读核查已交付文件，不重做布局或烧写。

```sh
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-new"
```

只接受全新输出目录。输入由[入口](__main__.py)逐文件挂载：

- `tdcarry/join-1`、`join-prod-1`、`join-plans-2`、`join-td-1` 和 `join-audit-1` 是[联合交付](../joint.md)的 data、native、plans、loaded 与 read。另见[各组原始交付](../README.md)及[路由组](../../tdroutes/divider/README.md)。
- 早期范围及新增归属来自 `tdcarry/model-1`、`select-cal-3`、`routing-extended-prepare-1`、`editable-3` 与 `tdpads/production` 的声明。可编程表只取其映射规则；每稿参数从实际交付读取。按活动资源逐项复查重叠写，同一站点的备选状态及未选开关不累计为本次写入。未被选用的时钟支路单列。
- `td/20270101-066b90fb` 为[36 份原件](../../td/README.md)。[检查器](check.py)先核对已归档的报告，再独立检查实际输入、布局、原生投影和完整 TD 文件。固定读取器与原汇总一起绑定在 `310d2fcd`。异常时查看私有 `private.log`；不从失败的部分报告认定覆盖。

# 串口监视器的寄存器与控制

起点 c413e0f1d，目标 yadan_monitor/timing-23。按[串口底账](../README.md)逐一检查 47 处时钟接收脚，分列片内和输出垫，不以逻辑真值或接线存在代替寄存器模式。

- 仅从其他试件的独立校准得到字段及可区分取值。用用户 PNL 的位置和属性、物理接收身份、专用及普通线分支选择写入，不挂目标传输。检查两路寄存器的输入 F、FX 或 MI、时钟边沿、复位有效方向和同步异步、复位值、使能及常量控制；共享字段必须同址同值。已属于时钟、走线或逻辑的地址单独列明，缺失或无法区分的取值保留未知。
- 分开导出按物理资源触发的写入和不带本次请求值的读回字典；读回时只从实发位解码。检查接收总数与选中实例、字段归属、已知位包括零的完整值、原始校验；按独立预期枚举单级保持、采样、复位与优先级。码本缺项、翻错控制和恢复另验。合图后核对原生实发结果，未完成整机行为复查前不由局部采样推断整机通过。
- 仅用已经授权的本机隔离环境、核 3 和互斥锁；原件、字段表和日志均在私有目录。无硬件访问，不启动厂商程序。

首次只用固定极性和常量选择码，CE、SR 部分接法无法解码。按[入口导体](../../../tdclock/access.py)在 162 份布局建码，另 71 份复查，均排除本次目标。第二次查到 CE3 中点别名未入表，且同一片两条寄存器的 SR 与常关同码。不能从有线直接推断复位启用。第三组以另三份同线换拼写的控制核对 CE3；保留 SR 歧义，核对独立设置与实际原生交付。

下一步用两份以上同类入口的异址单改校准 SR、INV、0 与恢复。如果有独立的额外位，必须从真实入口及完整码中反查所有者，已经由路由声明的位只核对不重复写入。取数缺少 MI 接线另由原始综合网表与独立控制核实，不从缺线本身推断高低。

## 在私有归档复跑

A 是已授权的 through197 私有归档根，目标原件在 tddata/special-28e455b1/yadan_monitor/timing-23。取逻辑核 3 和 .td-session.lock 排他锁，程序自行取锁。两步都要用新目录。第一步只挂目标布局，不挂目标镜像，使用目标外培训与复核的 233 份布局、原[位置校准](../../../tdcarry/selector.md)和下列输入：

- tdclock 的 5db6a3ee、217761e7；tdpads 的 serial-settings-read-1、serial-extra-1。
- tdcarry 的 select-training-1、select-training-2、select-test-1、select-test-2、modes-enable-fields-2、serial-inventory-2、serial-logic-plan-1、serial-logic-captures-1、serial-clocks-halves-1、serial-control-vendor-1、serial-source-archive-1、serial-control-mi-sr-1、serial-control-mi-sr-reload-1。原始训练目录由[共享挂载入口](../../../tdcarry/replay.py)明确列出。

```bash
p="$A/tdcarry"
state=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.serial.state --archive "$A")
"${state[@]}" --out "$p/serial-state-new" prepare
"${state[@]}" --out "$p/serial-state-new-read" verify \
    --prepared "$p/serial-state-new" --native "$p/serial-integrated-native-7"
```

- data/extra.json 按原 Q 导体分配设置。由[串口图](../README.md)合并共享声明，只有原片内寄存器声明的位置可共同要求；本次使用原生第七版实际交付。另查时钟、P52 和一位复位开关的写入，不在 extra.json 重复领取。
- data/book.json 分开存片内 register 的物理坐标、端点和候选码及垫内寄存器选项，实际键为 registers 与 pad。码本有本次物理位置及接线前提，不是通用器件反查表。data/choices.json 只作独立预期，不能用于选择解码结果。data/shared.json 给出须从实际复位开关查证的关闭控制。
- 同入口复位试验只将 PNL 中临时 phyID、十六进制前缀 h/H 和 MACRO 属性值的大小写归一；仍逐项查改动、布局和接线。先前未区分 MACRO 导出大小写，及先访问改动对象再定位它的两版读取器分别停止在请求比较和对象查找处。最终从请求和重载原件重读。

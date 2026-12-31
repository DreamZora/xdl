# 第 118 阶段　两次请求不能只归还一次

**每笔请求都要单独交付时，用 `--ordered` 检查成交和编号。** [第 109 阶段](stage-109.md)的 `--response` 适合“一次告警可以同时响应多个触发”。派工器却要在收到编号 3 和 9 后各交付一次。若第一次取走 3 时误清两个槽，响应期限仍能通过，有序检查会在第 6 拍沿前报告 9 未交付。

## 跟踪两笔派工

从仓库根运行，需要 Python 3.11+ 和当前开发版 `xumi`。加 `--probe` 时还需要 Icarus 和 vvp。

```sh
cargo build --release --locked --bin xumi
d=experiments/stage118
python3 -m xumi_tools properties "$d/cases/dispatch.xum" \
  --ordered issue_id retire_id --accept accepted --deliver retired \
  --within 3 --cancel clear --sim "$d/tickets.jsonl" --probe dispatch.count
```

这份[六拍激励](../experiments/stage118/tickets.jsonl)在第 2、3 拍分别接受一笔，第 4、5 拍依次交付。输出是 `accepted=2`、`delivered=2`、`pending=[]`。内部占用数在各沿后依次为 0、1、2、1、0、0。把 `--within 3` 改为 `--within 1`，第 3 拍就到达第一笔的期限；报告 `expected=3, actual=null`，表示本拍没有发生交付。该例是检查前提太强，不能据此判定演示电路错误。

[内部观测](../experiments/stage118/probes/README.md)只从逻辑实例名和信号名定位，无须给设计另加调试端口。工具核验同一次输入的 Verilog 和 netmap，在临时测试台中按物理名称采样，并对照解释器的所有顶层输入输出。内部值标明 `engine=iverilog`，不是解释器直接返回的内部状态。初次复位前不采样，遇到未知位或顶层不一致拒绝交付探针结果。

## 什么可以直接检查

所有断言和计数均在单时钟上升沿前采样，首拍同步高复位。可用公开引脚，要求已知二态；存储、锁存、多域和异步复位不在这套工具的支持范围。内部观测限仿真，不作为断言引脚。[参数与 Python API](../experiments/stage118/README.md)给出了完整调用规则。

| 问题 | 命令片段 | 判据 |
| --- | --- | --- |
| 有效和就绪同时发生时是否真正交付 | `--assert retired --trigger offered --trigger grant` | 每次前提满足时，指定引脚应为 1；`--equals N` 可改为同宽范围内的其他位型 |
| 有效读数是否正好延迟两拍 | `--past code pixel --cycles 2 --trigger good --cancel clear` | 每个有效沿分别捕获 `code`，在第二个后继沿前比较 `pixel`。若省略触发条件，只比较已有完整历史的采样点 |
| 停顿时有效位或载荷是否变化 | `--stable offered grant retire_id --cancel clear` | 有效且未就绪后，下一沿前仍须有效且每个指定字段保持。恢复就绪的那一拍也要检查 |
| 交付是否足额且有序 | `--ordered issue_id retire_id --accept accepted --deliver retired` | 按编号先出队再入队，同拍换入可以，空队直通不可以。重复编号逐笔计数，不推断相同编号背后的隐藏身份 |
| 是否实际触及接受与交付重叠 | `--cover accepted retired` | 统计同拍全为 1 的次数和首次拍号，未命中返回 `not_triggered` |

同步复位或 `--cancel` 有效时，历史和未决事务清空，不处理本拍业务。覆盖只屏蔽复位。若不提供期限，截断轨迹后仍有未决项报 `pending`，不能仅凭该前缀判丢失。全部被取消、从未触发或仍未完成均返回 3；有实际反例返回 1。工具错误、超时和求解未知分别是 2、4、5。

## 同一条性质再查导出的硬件

```sh
python3 -m xumi_tools properties experiments/stage118/cases/pixel_delay.xum \
  --past code pixel --cycles 2 --trigger good --cancel clear --formal sv --depth 8
```

`--assert`、`--past`、`--stable` 和旧 `--response` 都能把仿真命令中的 `--sim FILE` 换成 `--formal sv|v|rtlil|gates`。需要 Yosys。其余规则只检查显式输入轨迹。单独的求解副本为历史值和对应有效位移位，取消时清空有效位。检查先从复位出发寻找触发、判定机会和真实反例，再从任意二态初值走完整个历史窗口。只有前提可达、实际有判定机会且任意窗口没有反例才报 `proved`。任意初值的反例可能无法从复位到达，只能使结论降为 `bounded`。所有复位出发的反例都在解释器中重放到首差。

## 实测与复跑

[预登记](../experiments/engineering/README.md)为 `9985029e`。内部探针 `e1390ed6`，历史与事务规则 `67728bec`，同拍断言 `1fc14f32`。用基线 `90e451d3` 默认 release 验收。以下使用普通 Xumi，无需新硬件语法或修改编译器；检查逻辑只存在于配套工具或外部测试台。

- [两个公开工程](../experiments/stage118/cases/README.md)的 4,105 拍光电采样和 1,452 拍派工，在解释及四种硬件输出综合前后逐拍对照独立模型。派工共接受 726 笔，交付 722 笔，取消 4 笔，240 拍同时收发。错拍、乱序和停顿变值均在第 4 拍首次检出；漏交第二笔在第 6 拍超期。只检查是否按时响应，或只核对已交付数据，均有漏检。
- [四格式结果](../experiments/stage118/cases/results.json)中，光电读数的两拍关系均获证明。派工队列稳定性仅在 8 拍内通过，因为任意初始状态可能违反读写指针与计数的关系。两条规则各有四份真实反例，原电路在相同前缀内不再违例。[同拍断言回归](../experiments/stage118/test_history.py)另在四格式上证明清空时编号为零，并重放四份“接受即交付”的错误前提。
- [独立预约器](../experiments/stage118/hold/README.md)的原版和五份故障版各测 13 组 89 拍，核对顶层及内部占用数。原版 36 笔预约中归还 25 笔、取消 8 笔、末尾未决 3 笔。顺序检查检出 16 组、停顿检查检出 14 组，存在重叠。另两份独立打印核销修改首稿各通过 18 组 94 拍。显式版要维护队列、取消和计数，属性版只需声明接受和归还条件及编号来源。每臂一份作答，不能估计总体效率。
- 七份保留设计和两个公开工程监测前后分别核对四种输出，字节不变。保留任务覆盖事务、停顿、覆盖和探针；同拍断言及固定延迟没有据此宣称独立迁移。数字和形式结果都不外推器件时序。

```sh
python3 -m unittest experiments.stage118.test_history experiments.stage118.test_probe \
  experiments.stage109.test_cli experiments.stage109.test_properties \
  experiments.stage25.test_formal experiments.stage25.test_trials
python3 -m experiments.stage118.cases --compiler target/release/xumi
python3 -m experiments.stage118.hold --compiler target/release/xumi
```

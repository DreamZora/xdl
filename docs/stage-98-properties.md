# 第 98 阶段　先检查握手，再核对应该轮到谁

同宽错接、停顿破坏和错误轮转需要不同的判据。在[双源单槽](../experiments/stage98/properties/Merge.xum)的 11 个源码故障中，静态接线清单检出 3 个，可复用的引脚检查组合检出 10 个。独立事务参考和 `xumi --sim` 带预期回放均检出全部 11 个，首次差异的拍号、相位、引脚和数值一致。**仅把优先级更新条件从“已接受”改为“有请求”，所有通用引脚检查仍通过。** 两个请求者同时竞争时，必须由工程规定服务次序。

## 用一个程序重放首差

只需开发版 `xumi`、[工程与 11 拍预期](../experiments/stage98/properties/README.md)及小写标准库。下例只修改临时目录中的源码。故障版第 4 拍沿前报告 `grant` 预期 2、实际 1，退出码 1。恢复正确源码后 11 拍全部通过。

```sh
p=experiments/stage98/properties
d=$(mktemp -d)
sed 's/admitted ? !choose_b/pending ? !choose_b/' "$p/Merge.xum" > "$d/Merge.xum"
target/release/xumi "$d/Merge.xum" --library-root stdlib --sim "$p/short.jsonl"
target/release/xumi "$p/Merge.xum" --library-root stdlib --sim "$p/short.jsonl"
```

错误定位到 `Merge.xum:19:32` 的授权输出。第 2 拍接受 A，第 3 拍槽满、两路仍请求、下游停顿。此时不得更改[第 18 行](../experiments/stage98/properties/Merge.xum#L18)的优先状态。错误版把优先级移回 A，第 4 拍下游恢复时先选了 A。定位到首个不同的引脚有助于回溯，不能把输出行当成错误来源。

## 各检查负责什么

- **静态结构。** [清单](../experiments/stage98/properties/wiring.json)覆盖槽的 8 个端口和上层数据选择。错接就绪、漏接换入、同宽数据互换都在仿真前报告实际和预期来源。把 `choose_b ? b : a` 等价地改为 `!choose_b ? a : b`，旧清单也会报差异。同步更新表达式后 9 项均通过。1,036 拍实际行为在改写前后以及恢复后均一致。清单约束表达式结构，不判逻辑等价。
- **通用引脚规则（F05）。** [检查器](../experiments/stage98/properties/checks.py)用 [Stream 和 Drain](../xumi_tools/observe/temporal.py)检查稳定性、取消、收支和连续就绪且无补充时的排空期限。再检查互斥、获准源是否有请求、按实际授权进入的字是否按序交付。所有引脚规则只读外部输入与真实输出，不读取仲裁参考。独热且来自请求者仍可能选错顺序，载荷相同也不能反推来源。
- **工程参考与原生回放（F13）。** [事务模型](../experiments/stage98/properties/oracle.py)只读输入，独立维护顺序、在途字及空槽残留值。当前编译器对模块内 `assert slot.valid_out` 报 `E_SYNTAX`，没有将外置监视器计作语言断言。普通工程可把独立的 `before` 与 `expect` 存入 JSONL，直接用 `xumi` 核对；需检查未触发原因时再用外部工具。对要检查的相位，原生回放需要预先给出所有输出的值，不能独自表达“未满足前提”或证明任意轨迹。检查逻辑不进入交付网表，四路均为 5 个状态位。

同步高复位优先。首次尝试用复位信号屏蔽组合授权被 `E_RESET` 拒绝，给子模块绑定组合复位也被拒绝。采用[第 94 阶段采样规则](../experiments/stage94/README.md)：复位沿观察旧输出但不记业务接受或交付，沿后检查新状态。跳过首次复位的沿前值。未知位另用显式事件与已知掩码，不作为二态授权处理。

## 同一输入的首个故障

[动态记录](measurements/stage-98/properties/dynamic.json)按每项检查分别保留首次失败。先无预期跑完全部输入，再以独立参考的最短失败前缀重放。下表“前”“后”对应上升沿前后，同一次沿使用相同输入。每次仅注入[一处行为故障](../experiments/stage98/properties/mutations.py)。

| 故障 | 工程参考及原生首差 | 可复用规则的观测 |
| --- | --- | --- |
| 同拍双授予 | 2 前，grant 1 → 3 | 2 前不互斥 |
| 把授权给另一来源 | 2 前，grant 1 → 2 | 两路均请求时不违反来源约束；该检查到 7 前才发现选了未请求的一路 |
| 互换 a 和 b | 2 后，dout 1 → 6 | 4 前实际交付时对不上接收字 |
| 满槽换入时漏接 B | 4 后，vo 1 → 0 | 4 后占用不符，单看排空期限在 5 后超时 |
| 就绪错接为请求 | 2 后，grant 0 → 2 | 3 后停顿期间数据改变 |
| 提前置有效 | 2 前，vo 0 → 1 | 2 后破坏保持 |
| 有效滞后一拍 | 2 后，vo 1 → 0 | 2 后占用不符 |
| 有效多留一拍 | 5 后，vo 0 → 1 | 5 后占用不符，6 前无在途字却再次交付 |
| 未补充时隐藏交付 | 5 前，vo 1 → 0 | 5 后排空超时 |
| 局部库把满标志复位至 1 | 1 后，vo 0 → 1 | 1 后取消失败 |
| 停顿时提前轮转 | 4 前，grant 2 → 1 | 所有通用规则均漏报 |

基准共 1,036 拍、2,071 个观察点，接受 439 个字，交付 423 个，复位取消 16 个，最后无在途项。298 次同拍替换，417 个停顿沿，9 次取消已被阻塞的输出。两路分别在竞争中获准 75、63 次。125 次具备排空前提，均按期完成。单独截断至第 1、2、3、5、9 拍，依次为未触发、待响应、缺少前提、已排空、已取消，不能把它们合计为成功次数。

[第 94 阶段的 Xumi 实现](../experiments/stage94/xumi/README.md)还按[相同输入](../experiments/stage94/spec.py)运行三个 FIFO 和两个仲裁器，各 256 拍。FIFO 依次接受 110、111、119 个字，交付 109、108、116 个，取消 1、3、3 个。深度 2 队列第 7 拍首次满足就绪且无补充，仍有一项在途，轨迹停在这里只能报未完成。第 8 拍有新字补入，排空计时中断，旧义务仍计入收支。独立仲裁器的授权在受阻时必须锁定，删除锁定后，2 路和 5 路均在第 3 拍沿前检出 2 → 1 的改选。

## 形式与四态的边界

[二态形式检查](stage-98-properties-formal.md)在四路输出上均证明复位后与独立参考等价。另查单步占用、来源、排空及 8 帧有限展开，导出 12 份 SAT 反例，均由 `xumi` 再现并在恢复后通过。停顿时提前轮转仍能通过局部形式属性，只有完整仲裁参考能区分。没有假设下游最终就绪，也不推断无条件活性。

[F65 四态回放](stage-98-properties-unknown.md)用独立仿真副本处理通用触发器使能和 LUT 地址。Yosys 0.52 的 LUT4 映射中，八位掩码寄存器 722 个事件有 320 个偏离，仅展开使能后仍有 166 个。依次执行 `lut2mux; dffunmap` 后立即写出，四路均恢复；14 个位宽的 28,184 个组合输入也在展开 LUT 后符合预期。保留原映射用于成本评估，不能把回放副本用于物理签核。

## 复测

合同 `3f9b6541`、编译拒绝与调整 `cdcbd926`、独立判据 `1fa386fe`、复测和归档 `a2f064d4`。使用第 94 阶段源码 `4a5e4b75`、开发版与小写库根。动态检查用 Python 3.10+，形式与四态专项另需 Yosys 及 Icarus，详见各自报告。

```sh
python3 -m experiments.stage98.properties --compiler target/release/xumi >target/properties.json
diff -u docs/measurements/stage-98/properties/dynamic.json target/properties.json
python3 -m unittest discover -s experiments/stage98/properties -t .
```

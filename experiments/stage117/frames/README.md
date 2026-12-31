# 两路压缩符号和独立元数据怎样组成完整帧

[拼帧器](code_frames.xum)先用 `flow.merge` 仲裁两路符号，再用 `flow.join` 把第 n 个获选符号与第 n 个元数据配对。两路生产者各自保持请求和载荷，直到自己的 `taken` 位在沿前有效。元数据独立保持到 `meta_valid & ready_meta`。所有交易在同步高复位未生效的上升沿登记。

从仓库根运行[十一拍示例](demo.jsonl)：

```sh
d=experiments/stage117
target/release/xumi "$d/frames/code_frames.xum" --sim "$d/frames/demo.jsonl" \
  --library-root "$d/lib" --library-root experiments/stage97/additions/gear/lib \
  --lib experiments/stage96/pipeline.xum --lib experiments/stage96/slot.xum
```

第 2～4 拍分别接收 A 的 3、B 的 2 和 A 的 6。第一项使用字典 1，编码为 `3×4+1=13`。第二项被过滤。第三项是不可丢弃的尾项，三位按位取反得到 1，使用字典 3，编码为 7。每个编码贡献 5 位，低位在先得到 `13+7×32=237`。第 7 拍沿后已能看到第一个七位字 109，第 10 拍上升沿才交付；第 11 拍交付末尾三位，数值为 1。

## 接口和取消语义

- 两路 W 位符号紧排，A 在低位。同步复位后两路同时有效时先取 A；阻塞后保持已选来源，只有实际接受才轮到另一方。配对槽允许弹出一对时同时补入两个新项。每次仲裁只维护一个来源选择，后续数据按全局顺序拼帧，不按来源分帧。
- 五位 `meta` 从高到低为末项、抑制、取反和两位字典编号。抑制只作用于非末项，已消费一次仲裁和一次元数据，算一次 `filtered`，即使变宽器暂时没有空间也能丢弃。每个保留项的 W+2 位从字典低位开始交给[变宽器](../../stage97/additions/gear/lib/trial/gearbox.xum)。未到末项时不自动补尾。
- [弹性流水](../../stage96/pipeline.xum)用 N 个独立槽传递 O 位数据、有效位数和尾标。第 i 个 `stop` 位只阻止该槽接收新项。仅在 `valid & take_data` 时交付低 `count` 位；末字 `last=1`，不得与下一帧混装。
- `flush` 只撤回发布槽里的一帧：本例调用者必须先停发、确认配对槽和变宽器已空，且该帧完整进入流水、尚未交付任何位。它不是上游复位。撤销时 `valid` 立即屏蔽，沿前仍可能看见旧的数据和尾标。任意位置取消用共同同步复位，上下游都丢弃未完成的工作，已经交付的半帧需由接收者放弃。首次复位沿前不作数值判定。

## 同一批激励对照两种接法

先 `cargo build --locked --release --bin xumi`，再用 Python 3.11+、Yosys 0.52、Icarus 12.0 复核：

```sh
python3 -m experiments.stage117.frames --compiler target/release/xumi > target/code-frames.json
cmp experiments/stage117/frames/results.json target/code-frames.json
```

[复测入口](__main__.py)默认使用冻结于 `f1feaedc` 的试用根。正式库纳入两个同合同模块后，加 `--library-root stdlib` 只将调用改为 `std.flow`。旧接法显式用第 97 阶段的 `trial.arb.round_robin`、`trial.queues.join2`，其余结构与激励不变。W=1 的配对与 W=6 的两组件超出声明覆盖，必须收到提示并继续执行。

[逐拍参考](oracle.py)先按各端口实际接受顺序配对，独立记录保留项的每一位和帧界；同时用[有界位队列](../../stage97/additions/gear/oracle.py)和流水槽模拟每次停顿、移出与补位，在最后一个输出端核销。原参考曾把复位撤回的请求误作仍有效，默认档第 233 拍沿前 `taken` 预期 1、实际 0；修正为只在仍有请求时锁定选择。收尾阶段开放全部级并持续接收，直至所有在途位交付。

使用 `90e451d3` 的默认 release，[四档 1,704 拍](results.json)都通过解释及四格式综合前后回放。接受 752 个符号和 748 个元数据，复位各取消 12 和 8 个未消费项，形成 740 对。过滤 249 对，其中 101 对发生在变宽器不能接收时。保留 491 对，共 2,419 位，其中交付 2,312 位、复位取消 86 位、发布前撤帧 21 位。共 179 个末项交付，169 个为短尾；633 次配对槽同拍双补位，持续竞争区共 245 次严格交替确认。

| W → 编码宽 → O，流水级 | 拍数 | 触发器 | 双 RTL 与字级组合单元：旧 → 新 | 门级组合单元：旧 → 新 | 最长级数：双 RTL 与字级 / 门级 | 反压级数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 3 → 5 → 7，2 | 397 | 51 | 194 → 198 | 196 → 200 | 16 / 13 | 11 |
| 3 → 5 → 7，1 | 374 | 39 | 175 → 179 | 177 → 181 | 16 / 13 | 9 |
| 1 → 3 → 8，2 | 365 | 52 | 183 → 185 | 190 → 192 | 15 / 13 | 11 |
| 6 → 8 → 3，3 | 568 | 50 | 194 → 201 | 201 → 208 | 16 / 15 | 14 |

Yosys `synth -flatten -noabc` 后从 `take_data` 到两个 `taken` 位的组合深度相等，增加流水级不切断反压。新旧触发器、总深度和反压深度均相同。两个临时单因素对照均重放完整引脚：合并器不对无效数据归零时少 W 个单元；仅使空闲时 B 端 ready 为低时少 1 个单元。这解释了新合同的 W+1 个额外组合单元。本工程只在请求有效时观察确认，不能把这些变体直接换给需要特定空闲电平的调用者。此处不推断器件 LUT 或频率。

默认档注入六个错误，解释器和四种硬件综合前后均在相同的首差停止。错接 B 的来源在第 26 拍沿后改变 `data`；丢弃被抑制的末项在第 2 拍沿后误报 `filtered`；配对前推送与把短尾当满字分别在第 5 拍沿后改变 `valid` 和 `count`；忽略暂停在第 97 拍沿后改变 `taken`；取消失效在第 9 拍沿前仍有 `valid`。恢复后重新核对整条轨迹。

## 使用方向接口串联过滤、变宽与流水

[成组接线版](links/code_frames.xum)用第 116 阶段的 `connect` 直接连接两处接口。可单独复用的[组合过滤器](links/filter.xum)让被丢弃的输入直接完成握手，不等下游恢复；未被丢弃的项按下游就绪反压。生产者须保持被阻塞的数据、有效位、丢弃条件和尾标。是否允许丢弃尾项由调用方决定，拼帧器对尾项强制保留。[变宽适配器](links/repack.xum)把每个输出节拍的尾标、有效长度和数据打成一个完整的流水项。两端口协议不同，因此不能只用一条 `connect` 越过变宽器。

```sh
d=experiments/stage117/frames
"$xumi" "$d/links/code_frames.xum" --lib "$d/links/filter.xum" --lib "$d/links/repack.xum" \
  --lib experiments/stage96/slot.xum --lib experiments/stage96/pipeline.xum \
  --library-root experiments/stage117/lib --library-root experiments/stage97/additions/gear/lib \
  --sim "$d/demo.jsonl"
python3 -m experiments.stage117.frames.links "$xumi" > target/frames-linked.json
cmp "$d/links/results.json" target/frames-linked.json
```

[对照](links/results.json)复用相同四档 1,704 拍，不增加独立样本数。四种格式的触发器、组合单元、最长组合深度和反压级数与直接接线版逐项相等。保尾、忽略停顿与撤帧三处故障在两版都落在相同首差拍、引脚和阶段。该方式减少跨层绑定，不会消除反压组合路径。

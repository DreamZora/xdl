# 两条分拣带，一个结算端

[分拣站](sorter.xum)把两条传送带上的包裹按组送过同一扇闸门。[计费](weigh.xum)选择毛重或扣除包装后的净重。接收方在每组末件真正交付时发布最大计费重量；[账本](audit.xum)在下一个闸门上升沿才将本次发布计入总数。

[首次独立验收](results.md)：两份解包程序都完成整机、故障重放和外部接收检查。查看[硬件成本与行为对照](results.md#表达方式功能与成本分别比较)。

## 单个 Xumi 即可运行

在本目录执行。工程清单显式指定标准库、试用库、六个子文件、时钟约束和两套引脚预期。时钟约束描述目标设计，事件文件另行覆盖不同速率、停钟及复位。

```sh
xumi project xumi.toml --config gross --events --summary
xumi project xumi.toml --config net --events --summary
out=$(mktemp -d)
xumi project xumi.toml --config net --events --summary --emit sv --map -o "$out/sorter.sv"
xumi project xumi.toml --config net --events --verify-map "$out/sorter.sv.map.json" --verify-sv "$out/sorter.sv"
xumi assist xumi.toml --config net --context --path sorter.decks.scale_a.tare
```

指定完整源码时也可以直接运行原生[反馈测试](feedback.xumb)。将 `--test feedback.xumb` 换为 `--plan feedback.toml` 可运行同题[显式计划](feedback.toml)。首次接受的一件在停钟期间没有交付，联合复位取消它。另四件交付后，直到账本计入本批且再过一个空闲沿才结束。

```sh
xumi bench sorter.xum --lib dispatch.xum --lib weigh.xum --lib hand/conveyor.xum \
  --lib receiver/peak_port.xum --lib receiver/peak_fold.xum --lib audit.xum \
  --library-root ../../stdlib --library-root ../stage179/lib --timing periods.xumt \
  --test feedback.xumb
```

[显式电路](hand/conveyor.xum)和生成版[接线合同](chain.json)均要求：锁定来源至末项握手、两槽存储、一个跨域槽。核对槽数不能只看正常吞吐；停止接收 20 拍仍只能接纳三件。

```sh
xumi wiring emit chain.json chain --library-root ../../stdlib --library-root ../stage179/lib > "$out/conveyor.xum"
xumi wiring check chain.json "$out/conveyor.xum" --library-root ../../stdlib --library-root ../stage179/lib
```

## 如何独立判断正确交付

[公共登记](../through183/README.md)与[题目](plan.md)先于验收冻结。[离线账本](oracle.py)按两个域各自的沿序号计算接收、退还信用和发布时刻。它不读取编译结果；[引脚判据](system.py)再按观测重建事务队列。每个事件都核对 9 个输出，首次复位前保留未知状态。对照用的 SV 测试台在复位前只检查两个可确定的输出。

| 工程档 | 事件数 | 复位后六次发布的重量 | 最后交付 → 记入账本的事件号 |
| --- | ---: | --- | --- |
| [gross](gross.jsonl) | 468 | 7、140、19、241、222、220 | 458 → 460 |
| [net](net.jsonl) | 376 | 3、136、0、188、211、129 | 366 → 368 |

- **扩展。** [原实现](original/weigh.xum)只按毛重结算。只更换称重叶，两处调用都使用新计费规则；关闭扣重时保持原行为。旧版打开扣重仍会在第 12 个事件实际给出 61，净重应为 52。
- **修复。** 互换同宽的袋重输入，毛重检查仍不能察觉。[来源合同](ownership.json)须指出第一条带接到了另一条带的袋重。净重首差为第 12 个事件沿后 52 → 58；[波形和故障包](witness.py)对照第 4、5 个逻辑时刻的源字段和第 22、23 个时刻的接收量。时间轴不是 ns。
- **等价重构。** 只替换传送通路，手写与生成版的引脚历史、状态、容量、四种输出经综合后的硬件成本必须分别一致。另把票号扩至 5 位以检验类型传递；同宽错轴、少一槽、绕过换钟和提前标记末件须被检出。
- **增量修改。** 同一会话更换输入，再把独立审计叶改为每批加三。保持旧判据会在第 36 个事件发现计数错误；撤回应复用旧计划并重新执行完整输入。分开记录片段编译、复用及整图 JIT。
- **下游。** [独立 SV 分拣站](station.sv)只拿到发送方 RTL 和[接收 IP](receiver/README.md)，自己实现次拍计数。完整 Xumi 与分开交付的两种接收方式都由外部 Icarus 和 Yosys 在综合前后核对。目标包用[同一审计叶](physical/README.md)单独验收，不把整机逻辑检查计作物理布线。

## 冻结后用 Actions 验收

在完整仓库根目录，使用解包的普通版和静态 ORC 版。宿主为 Linux x86-64、Python 3.11+、完整 Git 历史、bubblewrap、ldd 及[下游工具](../stage170/README.md)。原生路径只挂载程序、运行库和明确输入；下游路径不挂载生产程序或原工程。独立编排与预期均不参与用户命令的执行。

```sh
python3 -B -m experiments.stage183 "$x" --jit "$jit" --out "$RUNNER_TEMP/evidence/183"
```

也可用 `--engine interpreter` 或 `--engine orc` 指定单个程序。输出必须为新目录。每种引擎的 `checks.json` 分项记录试验、负例和恢复；展示的 `project`、`assist` 和 `wave` 使用解释器，显式事件、反馈、增量请求及故障重放另核对所选引擎。用对应程序执行 `xumi --replay-bundle fault.json` 只依据嵌入输入重放。修复源码之后再要求 `--verify-files` 应拒绝旧稿。总回执仅覆盖整机、接收方和审计叶的数字行为，两家器件结果和独立配对任务分别登记。

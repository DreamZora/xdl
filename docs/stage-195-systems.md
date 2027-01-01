# 用完整进出账目核对整机镜像

[第 195 阶段](roadmap.md#从算法改进到厂家对照) · [先行登记与复跑](../experiments/stage195/systems/README.md) · [档位与质量](studies/fabric-profiles.md)

**先看第 5 拍。** [收费闸机](../experiments/stage195/systems/toll/toll.xum)边收普通票边放行加急票，必须按旧票入账 2；[设备告警](../experiments/stage195/systems/alarm/alarm.xum)边确认通知边收正常样本，必须清通知并把 0 写入历史。只看最终引脚会漏掉中途错误：第 9 拍同步复位会抹去两笔记录。

这两个小工程的完整边界是票箱到收费账本、超限检测到历史记录。不同于[分拣站](../experiments/stage183/README.md)的双钟整机，本轮只需要单个上升沿时钟。每个工程有顶层、两个独立状态模块及工程时序。手写对照将费用加法换成逐位翻转条件，或将告警选择器换成置位与保持方程；状态数、端口、时钟与输入均不变。

## 单个 Xumi 交付

在仓库根，使用现成的 [HX8K 数据](../experiments/fabric/ice/README.md)和 [GateMate 数据](../experiments/fabric/gm/README.md)。以下引脚只给数字夹具使用：

```sh
d=experiments/stage195/systems
out=$(mktemp -d)
xumi implement "$d/toll/xumi.toml" --device-data "$DATA_ROOT/hx8k-ct256" \
  --pins "$d/hx8k.json" --seed 1 --out "$out/toll"
xumi implement "$d/alarm/xumi.toml" --device-data "$DATA_ROOT/ccgm1a1-fbga324" \
  --pins "$d/ccgm1a1.json" --seed 1 --out "$out/alarm"
```

加入 `--config hand`、换新目录即可对照。原包没有完整早晚角时序，改用 `--opt` 时要求明确拒绝。原包的 `worst_known_ideal_setup_ps` 是有延迟依据的路径中最小的**理想钟建立估计**，须与 `coverage` 一起看，无数据记空。不能据此判定频率、保持或电气行为。

## 从实际字节到独立账目

[宿主入口](../experiments/stage195/systems/__main__.py)在隔离进程运行原生命令。[账目](../experiments/stage195/systems/oracle.py)按已接收序列、未决项和实收费用计算预期，不调用编译器模拟。187 拍共 373 个观察点，包括所有相邻请求组合、反复阻塞、回绕、复位以及 40 拍连续样本。第 182 拍确认最后一笔告警并写入正常样本；两位历史为 2，宽历史为 6。闸机第 183 拍放行最后一张普通票，账本为 3。再看四拍，任何额外交付都应被发现。

- [两族独立恢复](../experiments/stage195/systems/physical.py)：将镜像、接口、引脚与测试台交给参考端。先解码实际连接和寄存器，再用 Icarus 对照沿前、沿后引脚，最后才交叉审计生产布局和图。故意让闸机读新票，输出 `ready,pending,tag,total` 在第 5 拍沿后应由 `11010` 错成 `11001`；告警只看单次超限时应在第 2 拍由 `10101` 错成 `01101`。
- [压力模型独立恢复](../experiments/stage195/systems/model.py)：固定 20 位 FF、112 个四输入表，136 个数据源可接 490 个接收脚。8,573 字节按低位在前，前 40 位为寄存器使能和时钟，随后 112 组各 17 位为表使能与真值，最后是按源排列的交叉开关。直接从镜像建立组合依赖和状态更新，分别从全零与全一初态回放。缺脚、冲突、悬空地址位影响真值、少记状态、首差都要拒绝。映射、布局和报告不得决定参考行为。
- 单角时序从交叉点、各物理表脚和时钟支路独立重算。每个寄存器的时钟到达为 10～18 ps，周期 100,000 ps，高低脉宽要求分别为 20 和 30 ps，独立裕量为 49,972 和 49,962 ps。逐组比较每个捕获脚的建立和保持，再检查获选方案的资源池、分数、配置与候选排序。缺保持模型的反例与超容量拒绝分别登记，不能当布通正例。

## 如何读矩阵

`summary.json` 中，`cases` 的键形如 `alarm-15/1/timing-3`。`register_sites` 按实例和位列出所选站点，`limiting` 记录压力模型各项最差端点。先比 `positive_cases` 中同一工程的实际交付和完整回放，再看 `versus_same_seed_default`：正的 `lut`、`switches` 表示多占用，正的 `slack_ps` 表示裕量增加。`rejected`、`fault_detected`、`failed` 各自计数；首差应和实际用例身份一起保留。

预登记提交 `5634be09`。以下是 Actions 的**预期矩阵**，实测结果以候选修订对应的原始回执为准：

| 任务 | 正常交付与回放 | 必须拒绝或检出 |
| --- | --- | --- |
| 每族原包 | 2 项工程 × 手写与默认 × 3 种子，另各恢复一次 | 2 次真实错误镜像的行为首差；缺场景的 18 次选档请求 |
| 单角压力模型 | 闸机与告警三种宽度各跑 11 项，另各自基础宽度恢复一次 | 2 次缺保持；告警宽 19 时需 21 个寄存器，11 项均不得交付 |

只按各自输入判定。数字压力模型不能填补真实器件的时序表、新目标或大系统覆盖；两项业务的优化收益要看实测同条件差值。此处不判厂商速度、不操作板卡。

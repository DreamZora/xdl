# 57c　SG13G2 时序包隔离验收

[预先登记的判据](../experiments/stage57sta/README.md)覆盖 [PipeAdd](../examples/stage10/PipeAdd.xum) 与 [LevelBridge](../examples/clocks/level.xum)。在移除原有目标专用工具的环境中，[显式扩展包](../extensions/ihp/sg13g2/package.toml)复现了全部 768 项数值观测及两项经审阅的豁免。保留 26 个负裕量和一组未决时钟关系。由此可以复核扩展迁移和给定条件下的时序，不能推断整机收敛、跨域可靠性或器件频率。

## 如何保证对照独立

[验收程序](../experiments/stage57sta/__main__.py)从 `git archive 2ffba66c xumi_tools` 取旧命令，在另一个新建目录只装通用工具，去掉 `timing`、`clockpaths`、`iceio`、`iceproduct` 和 `legacy.py`。只复制包清单及其列出的普通文件，首版 20 份。[第 61 阶段](stage-61.md)在 1.1.0 版的 27 份登记文件上重跑，归档更新包锁和编译器摘要，观测与结论不变。两边明确指定同一份 Xumi 二进制和三角 Liberty，均以典型角映射，使用 Yosys 0.52、ABC 和 OpenSTA 2.0.17。旧命令使用原目标配置。新单钟命令直接输入源码和约束，不提供 `[target]`。Xumi 生成包锁，通用工具验锁后才运行指定任务。

先验每件产物的原始摘要和新报告的包身份，再逐角核对时钟、例外、网表、SDC、引脚、每个 min/max 观测与日志。比较时将两种来源的目标配置按角色对齐，替换各次运行的身份令牌。新包额外记录的路径秒值由适配器核验，确认每项实际观测恰有一行后才从旧日志对照中去掉新增行。[归档](../experiments/stage57sta/results.json)保留真正的工具、模型和包文件摘要。

## 实测

每格为该角最差裕量，单位 ns。负数后括号中是负裕量项数。空格表示未测。

| 输入 | 快角 | 典型角 | 慢角 | 观测及结论 |
| --- | ---: | ---: | ---: | --- |
| PipeAdd 10 ns | 0.127701 | 0.164045 | 0.187212 | 246 项均满足 |
| PipeAdd 1 ns | 0.127701 | 0.073383 | −0.466097（16） | 246 项，慢角建立违例 |
| PipeAdd 10 ns，输出最小预算 −0.20 ns | −0.022299（5） | 0.062703 | 0.187212 | 246 项，快角保持违例 |
| 二分频 10 → 20 ns | 0.127425 | 0.190166 | 0.300115 | 12 项，所选路径满足 |
| 二分频 0.1 → 0.2 ns | −0.088108（1） | −0.183274（2） | −0.363849（2） | 12 项，三角均有违例 |
| 关系未知 | | 0.190166 | | 4 项，关系未决，退出码 3 |
| 审阅后指定异步 | | 0.190166 | | 只豁免第一级 2 项，第二级实查 2 项 |

单钟每角 41 对起止点各查 min 和 max，三组约束下物理网表相同。738 项均可追溯至 [P2](../experiments/constraints/modes/evidence/rtlil/views.tsv)。双钟每角检查源寄存器到一级、一级到二级各两项，实际触发边沿依次为上升、下降、下降。[第 24 阶段原表](../experiments/stage24/paths.tsv)覆盖其中 24 项，包含两项豁免。余下[快慢角 8 项](../experiments/stage57sta/divide.tsv)从旧工具失败前的 OpenSTA 日志独立提取。

旧版运行 10 → 20 ns 三角时在慢角第二级 max 返回 `E_SLACK`，未交付报告。[对照程序](../experiments/stage57sta/old_failure.py)保留该失败并在独立目录复跑旧分析函数，取得三角原始文件。到达、要求和裕量分别显示 10.242663、29.796684、19.554024 ns。由显示值相减得到 19.554021 ns，差 3 fs，超过旧判据的 2 fs。[新包](../extensions/ihp/sg13g2/engine/timing/common.py)先核对路径对象的秒值和单精度换算，再核对逐项显示与违例符号。三角 12 项旧日志均可逐行对上。成功交付该组三角报告的是新包。

## 搬移、重放和缺项

[故障注入](../experiments/stage57sta/faults.py)在副本中执行。保持相对路径整体搬移后，原锁及两份报告都能复验。改从空工作目录运行时，空扩展目录被拒绝，原工作目录的相对锁也不再匹配。在新工作目录按显式路径重新制锁，以绝对路径输入源码，重新生成并复验 246 项单钟与 12 项双钟结果。网表和 SDC 与前次相同，空目录没有产生文件。源码路径也参与报告身份，改变路径写法后应重建报告。

缺库、将典型角冒充快角、在原名模型末尾追加换行均被拒绝。修改包内双钟脚本使原生验锁和单钟任务同时拒绝旧锁。换约束后复验单钟报告、截断双钟日志后重放也分别失败。对真实单钟分析额外切断 `PipeAdd.left[0]` 到 `PipeAdd.total[4]`，OpenSTA 退出码仍为 0，min 和 max 各缺一项。任务报 `E_COVERAGE`，没有交付结果。

## 复测

需要 Python 3.11+、Git 和上述工具。先按[固定修订](../experiments/sta_probe/ihp/README.md#复现)准备三个 Liberty 文件，将目录记为 `$libs`。仅离线核验时只运行第一行。

```sh
python3 -m unittest discover -s experiments/stage57sta -t .
cargo build --release --locked
python3 -m experiments.stage57sta --compiler target/release/xumi --liberty "$libs" --compare
```

若需留存全部中间文件，附加 `--out` 指定尚不存在的目录。两套部署必须使用同一二进制。`--compare` 会显示重建后的 Xumi 摘要，允许它与归档不同，其余汇总字段须完全一致。上述结果不含布线寄生、实板、Vivado 或整机签核。

# 63　跨场景复位预算的独立 AI 修改

**两道题的四份首稿全部通过，均未触发修复。** 发送端和接收端预算在两个场景中相同时，放入共用的 `.xumt` 可以分别把两题的改动从 8 行缩到 2 行、从 9 行缩到 4 行。同题两侧的实际时序观测全部相同。若不同场景需要不同预算，仍须为各场景分别指定适用的约束，不能从本例推出合并规则。

## 题面和范围

[预登记与题面](../experiments/stage63edit/README.md)在 `68faadff` 冻结。[验收](../experiments/stage63edit/grade.py)修订 `93a54308` 在预检时发现缺少 Python 路径类的导入。投放前修订 `f476ec3d` 补全该导入，[两个初始模板](../experiments/stage63edit/templates.json)的三角路径与资源均一致。未改的原模板不满足新任务。候选为 `1831db4e` 启用 `experimental-reset-budgets` 的 release（SHA-256 前缀 `693db195`），时序包为 `5117da4d` 中的 ihp.sg13g2 1.2.0。

四个独立会话都未继承出题上下文，每个会话获得一个独立的匿名目录，含本题说明、顶层、子模块、约束及两份时钟场景文件。两种写法分别从原有两个场景表和事先迁移好的共用约束开始。投入比较的是预算变更和改名，首次迁移的开销未测。时间由各会话从读材料前到交付后记录，包含工具等待，部分会话重叠。隔离依靠独立上下文、分目录与操作约定，未做系统级访问审计。

| 投放次序与[首稿](../experiments/stage63edit/answers/) | 墙钟秒 | 改动文件 | 增加 / 删除行 | 首次公开诊断 | 修复次数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A 场景表 | 8.761 | 2 | 8 / 8 | 无 | 0 |
| B 共用约束 | 7.927 | 2 | 4 / 4 | 无 | 0 |
| B 场景表 | 9.328 | 3 | 9 / 9 | 无 | 0 |
| A 共用约束 | 7.025 | 1 | 2 / 2 | 无 | 0 |

原样首稿见 `e9c73e2f`。各会话首稿限时 300 秒，禁止自行编译和测试。仅编译或场景解析失败时允许一次 120 秒修复。所有首稿都在限定范围内，无额外文件。每题每种写法只有一份独立作答，不能推断效率排序或一般正确率。模型修订、token 数未测，真人评审暂不考虑。两份约束版首稿在旧编译器 `774f9e66` 上另查到 `budgets.xumt:10:5 E_TIMING_UNSUPPORTED`，场景版均能编译。

## 实测与隐藏故障

[完整归档](../experiments/stage63edit/results.json)见 `3fcf6c22`。A 要求发送端最小和最大延迟为 125、375 ps，接收端为 150、450 ps。B 将顶层接收端改名为 `sink_clear`，仅更新其延迟为 175、525 ps。两份 B 的修改都保留 `Toggle.rx_rst` 形参和原时钟域。两份 A 都没有更改硬件源码。

每份首稿均在[明确相关和已审阅异步两种场景](stage-61.md)重新运行三角 OpenSTA。复用[按电路方程推导的 62 对端点](../experiments/stage61inventory/test_inventory.py)，核对每角 124 项检查。异步场景每角仅豁免 4 项。每份合计 732 项真实时序观测、12 项豁免，144 项复位检查都在实际观测内。同题两侧的逐点报告摘要和单元种类、数量相同，共 41 个单元，其中 12 个触发器。这里只评估会影响时序交付的修改，未重测 CDC 协议或布线后时序。

每份另在副本注入四种错误，共 16 次，均被检出。

- 参考钟从接收域换成发送域，场景版在目标包报 `E_RESET`，共用约束版在 L0 报 `E_TIMING_TARGET`。
- 在审阅场景中遗漏一根复位预算或与共用约束重复，目标包报 `E_BUDGET`。
- 误改子模块调用处的复位形参名，两种写法都报 `E_RESET`。
- 将接收端最大延迟改成 0.6 ns。四次物理时序均满足该错误预算，只有对照任务给定的独立数值才能发现误填。端点完整和裕量为正均不能证明外部需求写得正确。

## 从仓库根复核

需 Python 3.11+，工具与三角模型见[双主钟复测](stage-61.md#完整复测)。还原原实验可检出 `3fcf6c22` 并按下列命令构建。使用后续已支持该写法的版本时直接指定对应编译器即可。比较会单列编译器摘要变化，其余归档须一致。题面已公开，后续运行只作为回归。

```sh
python3 -m unittest discover -s experiments/stage63edit -t .
cargo build --release --locked --bin xumi --features experimental-reset-budgets
work=$(mktemp -d)
python3 -m experiments.stage63edit --compiler target/release/xumi --liberty "$XUMI_LIBERTY" \
    --out "$work/templates" --preflight --compare
python3 -m experiments.stage63edit --compiler target/release/xumi --liberty "$XUMI_LIBERTY" \
    --out "$work/edits" --compare
```

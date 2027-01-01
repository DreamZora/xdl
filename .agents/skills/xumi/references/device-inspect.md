# 定位配置写入和取舍原因

有[器件目录](device-pack.md)时，把相关的站点、位号和开关放在同一次查询中。只想先看模式名、行号和资源池时，省略查询条件。以下命令从 Xumi 源码根运行：

```sh
xumi device inspect experiments/stage184/description --site cell --bit 1 --switch a
```

按 `matches` 的顺序看：

- `ports.I0` 应是 low → south。`line` 和 `mode_line` 定位原始站点与模式，查 `function` 确认地址顺序；不要按模式名猜行为。
- 位 1 应对应 cell 的参数 1，`value_if_one=true` 表示正极性。`owners` 列出潜在使用者，`default` 是初值，不是最终写入。交叉检查互斥资源、组触发条件和同位反写。
- a 应从 east 指向 south，延迟 7 ps，写位 4。重排后按名字重新查，不沿用旧图中的序号。

已有[原生实现](implement.md)交付时，直接用 `xumi device inspect --report build/report.json`，不必重跑。核对 `selection.source` 和 `profile`，再按[九档规则](profile.md)看 `criteria`、`decided_by`、`winner` 与 `runner_up`。差值是首选减次选；`occupied` 为负表示省资源，`slack_ps` 为负表示余量变少。`selection=null` 表示没有请求排序。

如果所有候选都被淘汰，把以 `E_IMPLEMENT: no eligible candidate: …` 结尾的标准错误保存为 `failure.log`，执行 `xumi device inspect --report failure.log`。用 `mapping_failures` 查未能布通的映射，`search_conflicts` 查局部尝试，`rejections` 查形成候选后的硬失败。`witness` 只能用于诊断。解释报告不代替独立镜像回读或时序签核。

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

## 从镜像读回真值

只有器件目录和二进制镜像时，先检查实际位值。以下样例只用一个字节，`--image` 放在目录后：

```sh
work=$(mktemp -d)
printf '\156' > "$work/xor.bit"
xumi device inspect experiments/stage184/description --image "$work/xor.bit" --site cell --bit 0 --switch a
```

`matches[0].values` 应为 `[false,true,true,false]`，已按逻辑行序处理反相。若某参数的多个字段解出不同值，该项为 `null`。位 0 的 `default=true`，但 `value=false`、`sent=true`，即显式写零。开关 a 的 `compatible=true` 只表示符合固定写入要求，不证明实际选路。若镜像无法唯一读回，核对[帧格式与原器件修订](../../../../docs/stage-196-inspect.md#只有镜像和器件目录如何读出真值)，不要按默认值猜。

## 查接收端可能接到哪些开关

在上例追加 `--wire south`，或按同一图的编号查 `--wire-id 2`。看 `incoming` 的来源、开关名、是否反相和 `conflict` 里的首个错位。上例的 `compatible_count` 为 1；换成字节 `66` 则为 0，位 4 应为 1，实际为 0。平行边分别计数，相容不代表实际选中。紧凑包没有线名，只用编号；不带镜像则只列连接。

## 换档后哪一处动了？

有同一设备、同一顶层的两份完整原生交付时，直接比较目录，无需原工程：

```sh
xumi device diff "$DEVICE" build-area build-timing
xumi device diff "$DEVICE" build-area build-timing --instance ledger
```

[九站例子](../../../../docs/stage-196-inspect.md#比较两次物理交付)中面积三级换时序三级，`sites` 应释放 lane1、启用 lane4，`image.changed_bytes` 为 2。
第二条适用于有 `ledger` 子实例的整机。查 `cells` 中具名对象的前后位置，未移动的也会列出。局部查询的镜像差值、资源和时序覆盖仍属整机。
换器件数据后分开审阅。文件混用或损坏时先找回原交付，不要改报告摘要。

# 为同一电路选择面积或时序

在已有可用器件数据、引脚表和完整约束的 [implement 工程](implement.md)中，将 `CONFIG`、`DEVICE`、`PINS` 分别设为配置名、器件目录和引脚表路径。固定输入和种子，只换档位和输出目录：

```sh
"$x" implement xumi.toml --config "$CONFIG" --device-data "$DEVICE" \
  --pins "$PINS" --seed 1 --opt area-2 --out build-area
"$x" implement xumi.toml --config "$CONFIG" --device-data "$DEVICE" \
  --pins "$PINS" --seed 1 --opt timing-2 --out build-timing
```

- `area-1`、`area-2`、`area-3` 越往后越优先省资源，三级先比资源压力。时序紧时用 `timing-1`、`timing-2`、`timing-3`，三级先保最紧端点的相对余量。
- `balanced-1` 比两项之和，`balanced-2` 比平方和，`balanced-3` 先比最紧一项。换档不会增加流水级，也不会放宽硬约束。只有一个合格方案时，九档应选同一个。
- 在 `report.json` 的 `optimization` 中核对生效档位、来源和修订。用 `winner` 与 `runner_up` 对应到 `candidates[].key`。`winner_minus_runner_up` 只列变化项：`occupied` 为正表示多占资源，`slack_ps` 为正表示该项多出余量。再查 `layout.json` 的实际位置与开关。
- 若单块 RAM 换成多块，按每个候选的 `required_endpoints` 核对本方案必查端点及 `slack_ps`。没有该字段时，所有候选都要覆盖 `reference_ps` 中的全部端点。报告只对共同端点作差；端点完全不同的方案，要分别看 `timing` 和 `limiting_endpoint`。
- 若同分后由 `peak` 决胜，先看 `optimization.peak_basis`。`local_channels` 时用 `candidates[].channels.used` 对照 `device_bindings.channels` 的各通道容量，检查 `limiting`、`coverage` 和默认导通支线。`legacy_pool` 是旧式全局池峰值，不能推断局部拥塞。
- 若候选没有分数，先查 `rejected` 中的缺项、超限和负裕量。不能删去保持检查或把半周期预算改成整周期来换结果。`witness` 仅用于定位违例。没有适用路径时只比资源；缺少模型不能按无路径处理。检查原始时序覆盖和独立镜像回放后再判断是否满足工程要求。
- `mapping_failures` 列出未通过的映射，`search_conflicts` 列出搜索得到解之前或期间遇到的典型冲突。具名包按站点名和开关名辨认同一个解；不要把局部开关序号当跨修订的身份。`layouts_exhaustive=false` 时没有穷尽其他布局。
- `layouts_exhaustive=true` 指已枚举本次交给求解器的各个映射的布局，可能有映射穷尽后没有合法位置，仍见 `mapping_failures`。它不保证枚举了所有逻辑分解，也不是时序签核。
- 若换档后看到不同的候选集，用 `"$x" device inspect --report build-area/report.json` 查 `selection.search_trials`。具名小图的默认搜索按偏好先尝试同端点同极性的并行开关，`reordered_rows` 数改变次序的入边行。`first_checked` 只是首个通过接线与配置复查的候选；它也可能因实际时序违例被拒。最终以 `winner` 和实交镜像为准。
- 同一组导线可接不同组合站点时，选档会比较本站资源和最慢表弧。大图若复用原走线另试位置，查 `selection.sampled_trials`：`route_calls` 是路由调用数，`same_terminal_proposals` 是去重和复核前的换位次数。缺弧、换线或配置冲突不能靠换位豁免。[两字节示例](../../../../experiments/stage188/site-order/README.md)的面积三级先试 1 号站，但合格的是 8 号。

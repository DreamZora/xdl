# 过特殊列能否在列内转弯

2027-01-02 UTC · `2eb75652` · [同图少两跳的反例](network.md)。既有图从普通逻辑块直接跨过 x8，但在该列本身不能转弯。TD 的 x6y53→x10y54 采用四跳而非六跳，第二、三次选择分别落在 x8y53、x8y54。该列为 [PIB](../../../docs/stage-194-eg4-public.md)，不能补出不存在的普通 LUT。沿用[错误瓦片、错位和重复开关反例](../../../docs/studies/pir-regressions.md)。

- 禁止从这一份走线的配置反推目标值。先仅给 54 份旧校准，扫描 x8、16、24、32 的单步和双步接线。候选只用原 [946 个字段](coverage.md)中的已见来源，排除零码及歧义。假设相对普通逻辑区的路由字段只平移，不变更选择含义；以当前逻辑块外推的锚点为基准，左右一列步距、上下一行步距内穷举整数帧和行内位置。每一候选须对全部有预期的位逐项比较，保留错误最少时仍不匹配的情况；不由多数票给字段定值。不得使内部表和已用字段相撞。
- 验证冻结的规则能否覆盖同一批 156 份旧布局在这四列的线，单列覆盖次数、冲突或不一致处，另以新种子 22、23 的三工程四策略共 24 份复核。正确地址、错误偏移、错误来源、缺少关键边和恢复均检查。若存在两个以上等价解释或者有明确错位，不能借用普通逻辑字段直接判通过。
- 足够确定时，保持旧程序、原生图其余 7,791 条边、接脚、表行和四种编辑不变，只增加 5 个特殊列位置的已知导体与方向开关，不增加 LUT 位置。四步路径须由数据恢复，不能人为指定。比较独立拓扑下界、Xumi 实际走线、TD 已封存的普通输出、内部完整物理路径和 1,259 个主帧的相对变化。即使与 TD 相同，也只能证明本次选择和字段一致，不满足完整器件要求。

## 离线校准与验证

沿用[逻辑区试验](coverage.md)的数组及目录。前 54 份给出 187 次过专列的一步和两步接线，其中 123 次可用已有来源码。在登记的 6,867 种偏移中，四列单独与合并均只剩一种解释，1,193 个位值都相同。错用未修正的普通位置会错 327 个，错一位和错一帧分别错 334、378 个。全址域排除已知真值、控制及其他已登记位的重叠，冻结唯一候选后再采集新布局。

```bash
special=("${coverage[@]}" --columns "$PRIVATE/owners")
"${special[@]}" --learn "$PILOT" "$OTHERS" "$RESERVE" "$FRESH" --out "$PRIVATE/special-cal"
python3 -B -m experiments.stage197.tddata.boards --history "$HISTORY" \
    --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR" --group special --out "$PRIVATE/special"
"${special[@]}" --challenge "$PRIVATE/owners" "$SERIAL" "$PRIVATE/switches" \
    --separate "$PRIVATE/selectors" --boundary "$PRIVATE/boundary" --new-designs "$PRIVATE/routing" \
    --review "$PRIVATE/grid-total" "$PRIVATE/ownership" --alignment "$PRIVATE/special-cal" "$PRIVATE/special" \
    --out "$PRIVATE/special-score"
```

没有满足条件接法的布局在原生查询中记作 `unobserved`，不能计作通过。只在本机保存 `alignment.json` 和逐项预期，不将厂商材料带到公共仓库。

## 同一程序只加位置数据

沿用[同图回放](network.md)的 Bash 数组。原生程序仍用 `5d18ae94`。新网络从钟脊上下的普通接线、专列的唯一位移、逐点有向邻接推导，不读取八处待测 PNL。在验收进程拿已交付的完整路径再和 TD 旧稿逐跳比较。原先不一致的走线只在与重载后的全部网络一致时复用同路传输，否则按前次方法另取新目录重编码。

```bash
data=("${common[@]}" --special "$PRIVATE/special-cal")
"${net[@]}" prepare "${data[@]}" --kit "$FIXED" --out "$PRIVATE/column"
joined=("${data[@]}" --production "$PRIVATE/column" --controls "$PRIVATE/two-td" "$PRIVATE/grid-td")
"${net[@]}" match "${joined[@]}" --out "$PRIVATE/spans"
"${net[@]}" compare "${joined[@]}" --reencoded "$PRIVATE/transfers" --out "$PRIVATE/column-comparison"
```

查 `across` 的 `special_hops` 和 `ordinary_same`；错误复查另去掉每一处特殊列的所有候选导入边，应在相同位置失去唯一前驱，恢复后反向读取结果不变。

撤回未达标的[配对搜索标签](../../../docs/stage-192-queue.md#配对正反向标签保留原来的分向存储)后，使用 [`2eb75652` 的 Actions 构建](https://github.com/DreamZora/xumi/actions/runs/53259120566) 与已编好的特殊列包，`recover --original "$PRIVATE/column" --kit "$FINAL" --out "$PRIVATE/column-final"`。将 `joined` 数组中 `--production` 的路径换成新目录，用同一批 TD 原件复核 `compare`。

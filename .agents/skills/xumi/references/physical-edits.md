# 在同一器件上连续改稿

在工程根运行，`first`、`second` 和 `restored` 必须是新目录：

```sh
xumi implement --session --device-data "$PART"
```

输入一行，等到返回 `status:"ok"` 再改源码、约束或初始化文件，再输入下一行。每行都是完整的参数数组；除器件目录外，选项不会从上一行继承。

```jsonl
["xumi.toml","--pins","pins.json","--out","first","--checkpoint"]
["xumi.toml","--pins","pins.json","--out","second"]
```

- 返回值就是该次的 `report.json`。`incremental.action` 为 `reuse` 表示重用布局布线，`repair` 表示局部重搜，`rebuild` 时看 `invalidated`。`changed_parameter_bits` 按站点统计改变的参数位数。仍应独立解码镜像并验证改动和未变部分。
- `status:"failed"` 时查看 `error`。成功发布的上一稿仍可用；修正后重发完整参数。输入 EOF 结束。器件在启动时固定；换器件、速度级或封装描述要重启。
- 默认沿用当前器件的求解方式。要在同一批位置上尝试保留未变支路，每次传 `--solver branch`，可加 `--threads 2`（默认 1）。`--solver negotiated` 显式选择原协商路由，不接收线程数。显式求解器不改变约束或时序判据。
- 每次指定相同的 `--opt area-3`，在第一稿后只给设计增加注释，再发第二稿。若约束、绑定和全部映射候选一致，应看到 `incremental.action="reuse"`，即使 `definitions_rebuilt` 非空。检查新稿的声明行、排名和镜像；`optimization.search_trials` 是原排名的工作量。改真值或读入磁盘检查点时，`invalidated=["ranking"]` 表示重新比较。逻辑修改导致清单变化时，重搜使用当次已生成的候选，不重复生成。

跨进程只需要显式保存的 `checkpoint.json` 和本次的完整设计、约束、器件输入。单次调用也可加 `--checkpoint`。检查点可以移动；不要编辑或重新格式化。

```sh
xumi implement xumi.toml --device-data "$PART" --pins pins.json \
  --resume first/checkpoint.json --out restored
```

检查点版本、完整性或当前输入下的原布局核对失败时，去掉 `--resume`，显式重建并另存新检查点。成功生成镜像不代表时序签核或上板通过。参阅[位流交付](implement.md)与[优化档位](profile.md)。

常驻命令会报告 `incremental.transfer`。例如只改一处初始化，核对 `rebuilt_frames` 和 `reused_frames`；连续校验可能使后续帧也需要重建。只复用了数据而重新计算流校验的帧另见 `replayed_crc_frames`。检查点不携带这个缓存，恢复时重新编码并交付完整镜像。

`incremental.timing` 分列 `reused_paths` 与 `reused_corners`。这两个值分别指理想参考下的端点路径数、未重算的传播角名称。改动条件开关时检查 `recomputed_corners`，不要只看单元和布线是否变更。时序签核状态仍以本次完整报告为准。

如果时钟控制器切换过备用源，即使只改参数也要核对实际开关是否仍然导通。遇到配置冲突，先查该位的表内容和备用控制写入，再用上一份成功输入复验。

[具名器件的连续帧](../../../../experiments/stage191/span/README.md)中，改一行真值可能改变内部 `$lut` 编号。接线与所有具名对象不变时，常驻命令可重绑这个匿名站点；查看本次网表和 `changed_parameter_bits`，不要按旧编号对接。即使 `action="reuse"`，改名仍要重算时序。传输另按实际字节判断；首个重组项从零起，含先行命令，按展开后的帧数计算。

固定真值门也可能与表一起改号。用[三脚分频器](../../../../experiments/stage190/reset/output_shadow/README.md)在同一会话依次传 `-P KEY=3`、`-P KEY=0`，镜像从 `08 00` 改为 `01 00`。若脚位与驱动保持不变，第二稿应复用 56 个站点，只改两位表参数。未选档的检查点恢复只有在源码、外部镜像不变而参数改变时，才尝试从具名接收脚重绑匿名组合门；不能借此给状态改名、改变固定真值或共享关系。

# 第 196 阶段 · 公开辅助命令判据

开发起点 `066a4f58`。按[第三轮入口](../README.md)和[第四轮配对要求](../../stage196ai/README.md)，这里只用已经公开的 184、185 夹具。两组可读同一份原始器件和原生输出，辅助组另从这些材料取得定位和取舍说明；辅助输出不携带参考解或验收判定。

## 命令与事先预期

在 Actions 从仓库根使用本次构建。回归入口为 `cargo test --locked --test fabric_device_inspect`。直接检查时：

```sh
d=experiments/stage184/description
xumi device inspect "$d" --site cell --bit 1 --switch a
h=experiments/stage185/hardware/lanes
xumi implement "$h/lanes.xum" --device-data "$h" --pins "$h/pins.json" --opt area-3 --out choices
xumi device inspect --report choices/report.json
```

- 具名查询共用一次器件装入，不读电路。按[一字节接线](../../stage184/description/README.md)，站点 cell 的 I0 应对应 low 和 south；配置位 1 在逻辑行 1 写正极性，地址脚换序后改到行 2。a 从 east 指向 south，延迟 7 ps，写位 4。只给编制包也须保留源位置。另加同端点反相边，换序后按名字取回各自的极性、延迟和配置；不能只看两个端点或依赖旧序号。
- 从[九条路](../../stage185/hardware/README.md)计算，1000 ps 下 area-3 首选 lane1，占 15，次选 lane8，占 17，资源差 −2；首选出口 q1。周期缩为 900 ps，lane1 应因 −90 ps 被淘汰；改为 339 ps 全部淘汰，最少违反为 1 ps。查原始失败诊断时只能报告见证和拒绝原因，不能给出胜者。未请求档位的普通回执不能猜一个默认档，缺弧不能显示为签核。
- 报告查询只用指定文件，不重新综合、求解或排序。只保留这份报告仍须能解释；重复键、找不到的胜者、缺字段和截断不能当作有效结果。未知站点、未知开关、越界位号、删除一行必要的配置偏移均须拒绝；恢复后重查。
- 对应[上游风险](../../../docs/studies/pir-regressions.md)：VPR 的局部编号会变化；只看型号与帧长可能掩盖 EG4 位映射缺项。沿用完整的器件装入检查，不另建宽松读取器。这里不引入外部求解器或真实器件资料。

## 不能在全体违例时丢弃其他候选的冲突

基线 `d6a99eff`。三百三十九 ps 时应能从离线失败记录区分两件事：能布通却至少违例 1 ps 的位置；另一组接法在搜索或复查时就失败。无赢家时也必须保留原先检出的映射错误、搜索冲突和是否穷举。反例与通过记录分别检查，解释器不得重新评分、代填结果或把失败报告当成功交付。没有物理名称的紧凑包要说明不支持具名开关查询，不能从无名推断器件一定是旧版本。

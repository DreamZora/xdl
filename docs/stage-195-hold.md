# 第 195 阶段：换布点能否降低输入保持风险？

2027-01-02 UTC，起点 `6a21f35a`。在新样本运行前登记。沿用[两角整机判据](stage-189-gm-systems.md)和[上游反例](studies/pir-regressions.md)。[原始记录](../experiments/stage189/coverage/evidence/53282127025/gatemate/gm-systems/coverage.json)中 118 组有 44 组需要额外正延迟，最大 3,795 ps。周期放宽不能修同沿保持。原包为 schema 1，不支持[按名称禁用开关](stage-188.md#在同一张图上禁用开关)。本轮只改 `implement --seed`，允许位置和路由一起变，不删站点或开关。

闸机、告警各分默认、手写两组。每组复用同作业种子 1、7、41，追加 2、3、4、5、6、8、9、10、11，逐份与种子 1 核对电路、输入文件、封装、原包和时序约束。全部 48 份须经隔离生产、独立镜像回放（187 周期、373 次观察），核对实际输入选择与已知段计费。错独热、错 IOES 源必须检出并恢复。已知同域和输出建立、保持须非负，并与 OpenSTA 核对，1 ns 压力后恢复原值。失败样本保留，不替补。

每份镜像按两个速度角、各实际 IOES 选源位分别合并路径。要求所有组允许上限非负、下限不大于零，才算额外最小延迟不必为正；不将零写成模型值。按最差下限最小、最紧上限最大、种子最小排序。每组分别列基线最佳与新增最佳，仅前者到后者的最差下限严格下降才记改善，另列全部满足条件的种子。不能以共享位数变化冒充改善。保留已知同域、输出余量及最紧输入路径。负结果不代表不存在更好的布点。IOES、脉宽和板级窗口仍未验证，不作时序签核。

在 GateMate 的 `targets/195` 作业完成[基线复查](stage-189-gm-systems.md#如何复查)后：

```sh
d="$RUNNER_TEMP/evidence"
python3 -B -m experiments.stage195.hold "$XUMI" "$d/systems195" "$d/gm-systems/coverage.json" "$d/gm-hold"
```

`gm-hold/summary.json` 按原组和新增组列结果；新增样本的 `coverage.json`、`sta.json` 与同目录内各工程交付一起复核。

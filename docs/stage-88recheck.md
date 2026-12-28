# 88c　独立复测的启动检查

**第一窗未获准，新增计时进程为零。** [首组](stage-88c.md)在共享主机上有 26 项触发停止条件。本次按[独立预登记](../experiments/stage88release/recheck/README.md#第二组采集前登记) `6efe4727`，只允许尝试一组新双窗。第一窗启动前连续三段各五次采样，要求一分钟负载不超过 8、调查完整，且未观察到[原监测清单](../experiments/stage78perf/__init__.py)中的并发工具。

| 预检段 | 一分钟负载范围 | 观察到工具的样本 | 进程信息读取失败 |
| --- | ---: | ---: | ---: |
| 1 | 2.44～2.57 | 5 / 5 | 0 |
| 2 | 2.33～2.44 | 5 / 5 | 0 |
| 3 | 2.22～2.33 | 5 / 5 | 0 |

[15 次采样](../experiments/stage88release/recheck/results/gate1.json.gz)每次都出现 `xmake`、`g++` 和 `ld` 各一个。负载符合要求，但工具条件未满足。进程名不能说明这些工具消耗的 CPU，也不能据此估计它们对交付耗时的影响。未启动第一窗，取消第二窗，未另选时间补采。

[复核记录](../experiments/stage88release/recheck/results/review.json.gz)绑定原功能归档、首组结论和独立峰值。由于本次没有时间样本，无法计算与历史停止项的交集，也无法判断其中哪些可以消除。首组的 26 项停止记录保持原判。[硬件回放与源映射](stage-88equiv.md)、[378 次独立峰值](stage-88c.md#独立峰值)仍是原组证据。默认程序未改变。

## 从仓库根离线复核

```sh
python3 -m experiments.stage88release.recheck.review
python3 -m unittest discover -s experiments/stage88release -t .
```

# 验证工具索引

这些工具由测试代码在 Python 侧调用。绑定[硬件库](../std/README.md)无需安装它们，电路中没有附加端口、寄存器或仿真回调。

| 任务 | 入口 | 条件与停止边界 |
| --- | --- | --- |
| 对齐沿前、沿后和有效期 | [points、Point](../../../xumi_tools/observe/points.py) | 单钟同步高有效复位。先校验两条轨迹的长度、序号、接口与完成行。只跳过首次复位的沿前样本。`known` 分开报告已知位丢失、新增及数值差异 |
| 反压、完成和排空 | [Stream、Completion、Drain](../../../xumi_tools/observe/temporal.py) | 每次重放新建。分别检查保持与交付、脉冲或黏滞完成、无补充且前提连续成立时的限期排空。前提缺失或轨迹提前结束须单列 |
| 查首差上游 | [Graph、mismatch](../../../xumi_tools/trace/__init__.py) | 从组合或同沿单钟 IR 与映射查静态依赖。存储读边界、历史和搜索上限会截断。候选位置仍需通过修改与独立回放确认 |

[GrantPair 的实际调用](../../stage22/runner.py)用 `Stream("valid_out", "ready_out", ["data_out", "source_b"])`，将来源与数据一起保持。单测只翻转停顿中的来源位，期望第 3 拍沿后出现 `Difference`，规则为 `hold`。从仓库根用 Python 3.10+ 复核。

```sh
python3 -m unittest experiments.stage22.test_stage22.Contracts.test_hold
```

逐拍队列模型另查顺序、数据及占用。跨域例须按事件检查，不能套用这个单钟监视器。有限轨迹无法证明所有输入下的活性。使用例和停止原因见[采样与断言](../../../docs/stage-12f.md)及[跨实例首差追踪](../../../docs/stage-12b.md)。

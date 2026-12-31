# 复验 1.0.1 的时钟、存储与时序

从仓库根运行。需要能从 Git 读取 `990f9b37`：该次验收的时钟、复位、跨域和存储源码、ROM 镜像、激励、外部约束、发行及构建记录一并固定。缺失历史输入时直接报错。

```sh
python3 -m unittest experiments.stage91.state.test_state
python3 -m experiments.stage91.state --compare
```

第一条离线核对 17 例。第二条用[原验收的三个 1.0.1 程序](../../../docs/stage-91-state.md#从仓库根复测)重跑，并与[归档](results.json)逐项比较；去掉 `--compare` 可将新报告输出到标准输出。第 97、98 阶段直接调用的样本生成器默认仍读取工作区源码。

要验证当前工程，请用当前 `xdl` 直接运行[时钟](../../../examples/clocks/)与[存储](../../../examples/storage/)示例。

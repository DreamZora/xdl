# 固定的第 52 阶段输入与第 78 阶段库修复

`python3 -m experiments.stage52compat --compiler "$exe" --compare` 用候选程序复核[原归档](results.json)全部 1,218 个请求。第 78 阶段改了 `XMaskMerge`。在八个受影响入口另建临时工程，只将该文件换回[原库](../stage78mask/before/XMaskMerge.xum)，保持原相对路径、其余文件、编译器和请求相同。输出的 `result` 保留原归档口径。省略 `--compare` 时只使用 1.0.0 的库。1.0.1 拆分后，实验在临时目录复原[冻结输入](../legacy_release.py)和原有相对路径，需保留包含 `3739ef93` 的 Git 历史。

两版都执行八个入口的前端和四格式输出，共 16 对完整请求。检查[差异清单](mask78.json)中每个键及其两个回复摘要，第一项是原源码，第二项为修复后源码。漏项、多项、回复变化都要失败。原输入集、计数及九组历史摘要不变。

- 八个入口的 `sources` 均改变，来自库中成员文件的 SHA-256 变化。其中 Widen、samples/Channel 和 samples/detail/Clip 未实例化该模块，IR 和四格式硬件相同。
- AlarmPanel、AudioMeter、alerts/Channel、MaskedPick 与 XMaskMerge 本身的 IR 和四种输出也改变。接口和时钟仍相同。检查实际结果见[第 22 阶段](../stage22/README.md)和[未知位测试](../stage78mask/README.md)。

这里区分同一源码下的编译器兼容性和改动库带来的硬件变化。不能把不同库的回复摘要作为同一输入的兼容证据。

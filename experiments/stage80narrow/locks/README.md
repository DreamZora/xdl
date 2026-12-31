# XNarrow　RC1 旧工程的锁与恢复

先固定 RC1 解包程序 `3ce5676c` 和开发版 `f80900b2`。第 76 阶段的 Python 工程工具调用各自的程序，根路径明确写入工程清单。RC1 的 `std.numeric` 及三个成员与当前源码逐字节一致，原版声明和实现不得随测试变动。

- [顶层](WidthAudit.xum)保留 9、13、26 位输入的低八位、补码限幅及溢出标志。每档至少测 −129、−128、127、128。看实际实例、参数、引脚和生成位置，按同一相对路径在不同目录分别做旧工程、带旧锁升级、新建及回退，比较签名、IR、四格式生成物、映射与解释轨迹。
- 将饱和结果改接截位。端口不变，`+128` 的限幅值从 127 变为 128。原锁须拒绝，另建锁可运行，旧库也不得接受新锁。另改声明与未实例化的同库成员，原锁都须拒绝。失败不得污染旧锁、原文件或已缓存结果。恢复后按原锁复测，切回旧程序。每次与无缓存重建比较。
- 本项只检查工程输入锁与实际程序，不能替代数值验证、器件时序及应用工程评估。

## 从根目录复测

需要 Python 3.11+、readelf、RC1 解包目录和开发版程序。`--out` 传新目录。工程锁由当前 Python 工程工具及所传编译器产生，未测试旧版 Python 工具本身的兼容性。

```sh
python3 -m experiments.stage80narrow.locks --old target/deliver/rc/dist/kit/xdl \
    --compiler target/release/xdl --out target/p80/locks/replay
cmp target/p80/locks/replay/results.json experiments/stage80narrow/locks/results.json
python3 -m unittest experiments.stage80narrow.locks.test_receipt
```

[两次重建](results.json)一致。[原锁](rc1-lock.json)覆盖声明、被调用实现及同库另外两个未使用成员。工程旧版和升级各三次重建，新目录和回退均命中既有缓存，每次另用干净进程重建比对。四组分别使用三档，每档九个组合输入。实现、声明、未使用成员和反向错锁四次均为 `E_LOCK`。新锁允许变异版构建，端口签名仍相同，128 的限幅值已错。切回命中原缓存，复测恢复为 127。

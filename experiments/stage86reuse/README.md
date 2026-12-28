# 86c 局部复用试验预登记

以 `4332b874` 静态 RC2 为 A，同文件独立进程为 R，另建目录只应用 [cones.patch](cones.patch) 为 B。目标是减少前向引用检查对未变后代的重复遍历。组合依赖、局部引脚编号和路径区间挂在相同的不可变特化定义上，用到才构造，随定义一起释放。新定义总从空表开始。沿用原来的来源、镜像、子定义传递失效和成功发布规则。查环时仍构建当前父图，报错按本次实例路径下钻。没有磁盘缓存、并行调度或默认变更。

- 用 86a 的 R6c、N4b 和原有 11 步修改序列。两窗各 102 轮，独立绑定 CPU 10、12，三进程每步的六种顺序各 17 次，次窗反向。记录初次建图，排除在重复统计之外。计时从开始保存或发请求到逐拍核对结束。另存收到回复、CPU、调度等待、驻留与峰值。每个修改快照另做计时外全新 V1 与 CLI 对照，核对来源、签名和双 RTL，所有输出及首错对照 86b。
- 对每个系统、窗口和步骤，计算配对比 B/√(AR) 的中位数，同版噪声取 exp(median(|ln(A/R)|))。有效修改为叶、端口、镜像及各自切回。每项用时中位比须低于 1/max(1.05, 同版噪声)，相对 A、R 也各自低于 1，噪声大于 1.10 记不确定。CPU 同口径单列。全部步骤逐项审查 P95，B 超过 A、R 两者较大值 10% 即标记尾部风险。进程最高峰按同一 10% 线检查。不得用长任务节省抵扣短反馈、错误或修复退化。
- 无行为差异、六项有效修改两窗两工程均有墙钟收益、尾部和峰值均不过线才考虑扩大试验。保留全部窗口。结果不推广到无前向引用、长期服务或真实设备。

## 从仓库根复测

依赖 Linux x86-64、Python 3.14、Rust 1.99、RC2 的 Cargo 离线依赖和完整 Git 历史。保持 [86a](../stage86edits/) 的工程和固件输入。准备一份与 [RC2 静态包](../stage83build/) 相同的程序，不要用普通 release 代替。所有写入目录应为新路径。

```sh
python3 -m experiments.stage86reuse.build target/cones
cmp experiments/stage86reuse/build.json target/cones/build.json
python3 -m experiments.stage86reuse.count target/cone-count
cmp experiments/stage86reuse/counts.json target/cone-count/counts.json
python3 -m experiments.stage86reuse --compiler target/p83build/one/dist/kit/xdl \
  --work target/cones --out target/cone-pairs
python3 -m experiments.stage86reuse --check target/cone-pairs
```

[count.py](count.py) 对两份临时源码分别加标记，调试程序每次真正计算依赖摘要时写出特化符号，每次建当层图时写出当前实例路径。逐步核对全部事件、实际查环顺序、回复和相对 RC2 减少的构造。该命令没有计时。正式计时另用未插桩的静态 release。两窗绑定两个物理核上的不同逻辑 CPU，验证自身和子进程属于同一私有调度组。仍与其他用户任务分时共享。RSS 与高水位取自每条回复后编译器进程的 /proc，后者含预热，不能拆成单步的额外内存。

离线核对用 `python3 -m experiments.stage86reuse --check` 和 `python3 -m unittest discover -s experiments/stage86reuse -t .`。判据未过也能复核归档，是否扩展试验另看结果的 `passed`。

## 另查大扇入扇出的生命周期

把[既有共享组合锥](../hierarchy_probe/fanout.py)放入常驻会话。N 为 32、64、128、256、512。每个输出都依赖全部 N 个输入，保存的输入与路径索引随 N 的平方增长。一次只保留上次成功构建。修改子模块时，旧定义可能与新图同时占空间。专门考察这种情况下的峰值，和双窗有效修改计时分开。

每档让 A、R、B 各启动三个独立进程，按 ARB、RBA、BAR 轮换。核对首建、只改父连接、形成组合环、撤销、只在叶开头增加空行、恢复原叶和最终只保留单模块。逐步记录实际回复、RSS 与进程累计峰值。首次和改叶后的高水位分列。试验峰值超过两份原版较大值 10% 即保留回退。固定二进制与输入，不按结果调整规模或阈值。只测内存和行为，不计时。

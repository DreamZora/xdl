# 88f　隔离核验器的接口与行结构保护

## 预登记

固定 [88e](../../docs/stage-88e.md#采纳前的限制) 试验版为 A，只在独立的 B 上修复两处限制。保留 RC2 和全部旧补丁，不将旧的时间、峰值或硬件回放计成新程序的结果。

1. 先从 Rust 调用 `SavedMap::verify`，复现直接网表在仿真选项下被接受的错误。B 必须拒绝并带上顶层源码位置和 `E_TARGET`。原 CLI 仍在严格解析后优先报告选项冲突。两种源注释开关、正常映射、过期映射、普通 RTL 仿真模式和原有借用接口要分开验证。
2. 另用测试副本在生成端故意改变字级和门级的单元、导线行结构，直接触发紧凑比较。A 要能复现原断言问题，B 须保守拒绝并能正常继续下一次核验。错误输入和错误生成端不能因恰好使用相同标记而相互抵消。测试故障只进入额外 Rust 测试副本。
3. B 的静态 CLI 与 A 在 [88e 全部工程和错误回执](../stage88verify/results/controls.json.gz)及 91 个行变体上逐一对照。只允许程序身份变化，核对实际生成物、首错、所有回复与退出状态。此处不启动正式计时或峰值测试。

## 从仓库根复测

准备 [88e 的环境](../stage88verify/README.md#从仓库根复测)和完整 Git 历史。使用新工作目录。[构建器](build.py)按 88e 的 Rust 归档和三个补丁复建 A、B，只在 B 上再叠加[保护补丁](guard.patch)。A 也可以在独立工作区中复用按字节核对过的 88e 静态试验版和源码。下列命令从空目录开始，两份都重建。

```sh
set -eu
work=target/p88guard-fresh
taskset -c 0-7 python3 -m experiments.stage88guard.build "$work"
taskset -c 0-3 python3 -m experiments.stage88guard.rust "$work" A
taskset -c 4-7 python3 -m experiments.stage88guard.rust "$work" B
taskset -c 0-3 python3 -m experiments.stage88guard.prepare "$work"
taskset -c 3 python3 -m experiments.stage88guard.extra "$work"
taskset -c 3 python3 -m experiments.stage88guard.review "$work" --capture
```

[Rust 实跑](rust.py)另解出两棵完整测试树。先核对源文件与静态构建对应，再安装[库调用测试](guard_api.rs)和[测试专用的内部故障](guard_injected.rs)。只在测试副本的 `cfg(test)` 加入一处转交，故障按线程隔离。普通命令行程序没有故障开关。A 的两个目标均应出现已知失败，脚本要求 Cargo 退出 101，离线复核再检查失败内容和次数。B 要通过同样四个测试，随后检查格式、Clippy 和全部默认测试。`--capture` 从日志读取测试名、错误、恢复结果与计数，把临时目录前缀替换成 `<workspace>`，保留两版首次结果。

[工程复核](prepare.py)重建输出、真实旧表与错误实体。[附加复测](extra.py)按 88e 的 RAM 样本重新生成全部变体，并在新目录复跑[独立的首错组合](../stage88equive/matrix.py)。[离线复核](review.py)直接对照原版输入、输出和每次命令的回执，不能以退出码相同代替错误消息与位置相同。

```sh
python3 -m experiments.stage88guard.review
python3 -m unittest discover -s experiments/stage88guard -t .
```

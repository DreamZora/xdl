# 47f　组合变换、状态与别名

## 事前约定

按 [45c 第五项](../../docs/stage-45c.md#有限验收范围)，用两个独立采样的编码通道检验复用粒度。基线 `776cfdb`，使用已构建的 P43 默认与 ORC 程序。目标是判断现有参数模块能否使组合计算、状态和依赖身份同时可核对。语言和标准库保持原样。

- 每个通道并列两次相同的 8 位格雷码变换，再算一份 5 位预览，随后各自带两级可停顿的有效位和数据。两个调用包分别用 A 和 B 引用同一逻辑键。同一文件重复导入同一键已探测到 `E_IMPORT`，保留此拒绝。原例使用自定义库的组合和有状态封装，内部调用 `std.coding` 和 `std.queues`。对照直接调用标准库、纯组合表达式在调用点展开的写法，以及替换私有叶后的另一份结果。内联只给出假设纯函数展开后的普通 Xumi 成本，不声称已支持函数语法。
- 用独立逐位和历史模型核对所有输出，区分重复相同表达式与独立输入。覆盖不同方向停顿、有效与无效数据、复位取消与恢复。独立核对实际 IR 特化数和每条实例路径，检查状态在两个调用点隔离。使用解释器、ORC、双 RTL、字级与直接门级综合前后交叉回放，记录触发器、组合单元与路径。
- 检验锁内容被篡改、只换一侧映射、错误重锁、改名、私有叶替换与撤销。每步比较缓存侧与干净构建、真实重建单元、输出和诊断。测量限定同一工作负载，不能从一例推广性能结论。
- 试验用展开后的 IR 检查普通模块能否安全视作只含组合逻辑的封闭变换。限定明确支持的节点和子模块，拒绝状态、隐藏的逐层状态、跨域、递归和未知结构。私有成员不能从外部调用。保留原生函数调用的拒绝。没有独立的硬件、修改或诊断优势时，继续使用普通 Xumi 与工程检查工具。

## 从仓库根复测

```sh
python3 -m unittest discover -s experiments/stage47f -t .
python3 -m xumi_tools project examples/stage47f/xumi.toml --compiler target/p43/default/release/xumi --locked
python3 -m experiments.stage47f --compiler target/p43/default/release/xumi --orc target/p43/jit/release/xumi --compare
python3 -m experiments.stage47f.hardware --compiler target/p43/default/release/xumi --jobs 2 --compare
```

Python 3.11+。可替换为独立目录的默认 release 与启用 `llvm-orc` 的 release 二进制，后者运行时需要 LLVM 21 共享库。硬件命令还需 Icarus、Yosys、nextpnr-ice40、IceStorm、HX1K 与 [11 的模型和目标包](../../docs/stage-11.md)。硬件归档包含具体工具和模型摘要，换版本要单列，不能自动更新通过。每次工作目录打印在首行，位于 `target/stage47f/`。两条命令均不会覆盖源码或仓库归档。

- [results.json](results.json) 保存工程锁、输出摘要、特化和实例、负例、冷热修改对照。时间另写本地 `times_ns.json`，以纳秒计，含清单解析、锁校验或写入、快照、缓存和必要的重编译及重放。仅用于排查，未控制外部负载和运行顺序。
- [hardware.json](hardware.json) 保存 16 组实际导出、综合、器件与解码路径。工程命令会核对两份归档对应的锁、输入、netmap 和观测数。两条 `--compare` 命令仅允许 Xumi 可执行文件摘要变化并显式报告。复建其它配置可在临时副本去掉 `--compare`，两份结果同步复审。
- [判断与保留边界](../../docs/stage-47f.md)。程序用预先编译并成功检查的 IR 作分析，不修改语言和标准库。

# 49　语言和工程复测

**默认启用局部类型及定宽位操作。** 本次重建使用完整历史的干净副本 `edc4926b1097e313ffa25409171557954ac5840dd6a5ab7e72ef3aa80b1d6521`。这是 [F33 采纳](stage-48.md)后的截面。之后的 [std.words](stage-48e.md) 和 [F34](stage-50.md) 单独验收，最终合并见 [51](stage-51.md)。

## 同一源码的六个构建

[程序摘要](../experiments/stage49/SHA256SUMS)对应下表。每组先构建 release，随后运行锁定依赖的 `cargo test --all-targets` 和 Clippy 拒绝所有警告。每组默认忽略的 10 项另用 release 单线程实跑，包含导出的真实存储向量和 MCU 轨迹。下表各行共享用例，不合计为不同测试。

| 构建 | 开关 | 常规通过 | 另跑通过 |
| --- | --- | ---: | ---: |
| default | 默认 | 377 | 10 |
| legacy | `--no-default-features` | 371 | 10 |
| forward | `experimental-ram-forwarding` | 377 | 10 |
| word | `experimental-rtlil-forwarding` | 377 | 10 |
| combined | 两种转发与 `llvm-orc` | 396 | 10 |
| jit | `llvm-orc` | 396 | 10 |

格式检查与两个历史特性别名单独通过。[Python 汇总](../experiments/stage49/results.json)含 498 个模块、2,103 项，六组均完整。每个组的日志名指向本地运行目录。第五阶段 52 项及补充验证通过，SV、Verilog 分别通过 38 个打包宽度样本和 36 组 3,746 条输入、190 条嵌套样本。Linux x86-64 的静态默认程序摘要为 `65e2ef7427ea994838ae53ad8ef6ffc6638d63172009f984533858f0c213fe00`，无共享库依赖，空环境回放 Blink 五条均通过。

## 实际工程与反例

- [分派器](stage-41.md)重做 12 份映射和 226,728 次检查。[队列等价](stage-41proof.md)与[按延迟绑定](stage-41bind.md)重跑硬件及反例，保留慢角建立违例和误切检查。通过判据是复现数据和检测故障。
- [独立局部类型修改](stage-45ai.md)用同一批首稿复跑。未追加独立作答次数。[处理器与坐标旋转](stage-48b.md)在冻结候选与默认版间复查产物，另跑[保留工程的证明](stage-48hold.md)和[位操作的硬件、四态对照](stage-48hw.md)。后者复用了冻结 ORC，最终版 ORC 对照见 51。
- [第 45c 阶段](stage-45c.md)列出的八类问题在[最终表](stage-51.md)按责任层分别交代。这里未引入新的语法或隐式库绑定。

复测时在完整副本切到上列修订。可从新版仓库取 [六组构建脚本](../experiments/stage51/rebuild.sh)在该副本中运行，历史版使用调试测试配置。另按各报告中的复测命令准备固定的 Liberty、Icarus、Yosys、LLVM 21 和冻结编译器。静态版在独立目标目录设置 `RUSTFLAGS="-C target-feature=+crt-static"`，并用 `cargo build --locked --release --target x86_64-unknown-linux-gnu --bin xumi` 构建。

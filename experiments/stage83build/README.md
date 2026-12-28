# 83 双目录构建与快速检查

从仓库根运行，准备[第 77 阶段](../stage77/README.md)的构建环境及原版 RC1 工作目录。提供完整可信 Git 修订和全新目录。构建在两个各自独立的干净克隆内进行，最多并行两组，每组 Cargo 选项为 `-j4`。保留各自的源树、静态内包、外包、安装目录、动态默认及 LLVM 21 ORC 程序和 F45 交叉报告。

```sh
set -eu
python3 -m unittest experiments.stage83build.test_build
sh experiments/stage83build/recheck.sh "$rev" "$rc1" "$work"
python3 -m experiments.stage83build "$rev" "$work/one" "$work/two" "$rc1" --quick
```

- 第一条只验证内存中的报告反例。第二条先运行 F45、F50、安装包和报告摘要测试，包含旧版联合输出重放、缺项、篡改、清单换版和重算摘要。之后构建并执行两组实际程序。第三条可独立审查已有产物和短测。
- 每组静态程序各在两处隔离目录回放 35 条命令，包含 8 次预期失败。对比 RC1 时仅允许版本命令输出变化。三种构建核对 BlockFold、同步复位预算和 65,536 份全积预期，另验四种硬件输出综合前后。用另一组独立回执复核内包和静态程序，检查同修订的实际源码、标准库、锁与两份安装内容。相同文件或硬链接复用不能作为两份构建证据。
- 对照 RC1，外包中预期改变的文件为 xdl、manifest.json、[XMaskMerge](../../stdlib/trial/XMaskMerge.xdl)、[START](../stage72/START.md)、[SUPPORT](SUPPORT.md)、[CHANGES](CHANGES.md)、[LIBRARIES](LIBRARIES.md)及记录这些摘要的 release.json。其余试用项、库和示例应逐字节相同。用原版 RC1 替换程序后重写清单、错用旧动态程序和对调两个动态程序各须拒绝，见 `mismatch.log`。
- 在第二份检出中跑 quick，显式指定解包程序。核对 R7 缓存、N4b 轮询和 R8 固件短测，保留各自原始报告。启动完整系统和矩阵前查验 `pair.json` 和错版检查的返回码。最终仍须按[候选验收单](../../docs/release-checklist.md#83-第二候选的增量验收)独立复查矩阵、迁移、系统、工具、器件和性能。快速检查只证明本层结果。
- 此流程针对受信本地构建。核验已有归档还需另行取得并比对可信的 SHA-256。工作目录中的摘要和版本字符串无法单独证明来源。

在完整复测结束后用 `python3 -m experiments.stage83build.archive "$newdir" --from-work "$work"` 收集两次相同构建的一份原始 F45、隔离记录、外包清单、错版日志、两份构建签收与三个短测报告。以后用 `python3 -m experiments.stage83build.archive "$newdir"` 离线重验。离线检查不执行程序，不检验本机二进制是否与记录相同。

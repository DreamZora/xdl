# 从 RC2 迁至正式包与恢复

以 [RC2 的实际交付记录](../stage83mig/results.json)为旧基线，使用两个版本解包后的静态编译器、各自随包的 `stdlib` 和示例，另从正式修订构建可选 ORC。不能把工作树程序、改版本字符串或历史跑分当作正式包。两个完整安装目录各需包含原归档、`dist/kit`、`f45.json`、普通和 JIT 程序。仅运行可信的历史工具与程序。依赖 Linux x86-64 非特权用户、Python 3.11+、readelf、LLVM 21 及完整 Git 历史。

## 验收条件

- 包内程序、库、示例、声明、版本、渠道、源码和独立构建证据相符。RC2 与 1.0 的库、示例应逐文件完全相同。此处不扩大历史兼容范围。
- 沿用 [76 的工程和独立向量](../stage76/)，依次执行基线、原项目升级、独立新建、回退，最后用单独备份的旧程序恢复旧错误包。比较全部 45 个默认签名、文件和扩展锁、端口位置、四种输出、源位置、命令行和 V1。旧锁原样使用，跨版本错误包双向拒绝，同版本须复现相同首差。缓存只允许同程序的回退命中。逐次核对七种外部故障、原样重试和恢复。
- 另测 `std.bits` 和旧总索引 `trial.xdl`。即便只用 XStored，总索引仍依赖 XMaskMerge。把已锁定的掩码源码临时换回 RC1 文件，默认和显式验锁、冷热均应拒绝，复原后可继续构建，原锁与输入不变。
- 用两版外置编辑器交叉搭配两版静态程序。逐项检查跨文件未保存修改与目录冲突、精确键覆盖、锁阻止重命名及撤销后恢复。编辑器来自固定源码，不随静态包发送。
- 使用 [83 既有穷举](../stage83mig/library.py)在 RC2、1.0 以及 1.0 的显式 ORC 上分别核对 74,496 个已知输入，逐行验证全部输出和引擎名。未知位与硬件开销由标准库验证单列。

## 从仓库根复验

以下 `build` 为独立双目录重建记录。`work` 必须是安装目录外尚不存在的路径。临时文件中含本机路径，仓库只保存去掉本机路径的复核记录。

```sh
python3 -m experiments.release_migration --old target/p83build/one --new target/v1/one \
  --build experiments/release/build.json --work target/v1/recheck-migration
python3 -m experiments.stage76.audit target/v1/recheck-migration/protocol
python3 -m experiments.release_migration
python3 -m unittest discover -s experiments/release_migration -t .
```

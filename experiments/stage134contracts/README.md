# 复测原生流合同

[九拍单槽](slot.jsonl)演示同时替换、相邻完成、反压、计时中断、限期排空和复位取消。实际命令与首差重放见[流合同](../../docs/stage-134-contracts.md)。用户只需要 `xumi`、[设计](slot.xum)和输入。

从仓库根运行：

```sh
cargo test --locked --test native_contracts
cargo build --locked --release --bin xumi
python3 -m experiments.stage134contracts.isolated target/release/xumi
```

最后一条是 Linux x86-64 开发机验收，需 Python 3.11+、bubblewrap 和可用的用户命名空间。宿主复用[独立轨迹和故障](../stage47d/__main__.py)，逐项调用隔离的 `/xumi contracts`；只挂载候选程序、系统运行库和临时测试数据，清空环境并断网。没有 Python、仓库、脚本或外部仿真器参与隔离进程。

- 对照[历史结果](../stage47d/results.json)中 22 组轨迹的首差、覆盖、边沿、输入和输出，12 个失败或未知前缀另起进程重放。核对 11 项拒绝。检查器修订和绑定它的前缀摘要随程序改变。
- 新用例核对 3 次完成、2 拍排空和 1 次复位取消。期限改为 1 时第 3 拍沿后失败；泄漏无效数据时 `zero` 第 7 拍失败，`ignore` 允许，恢复后同输入再通过。部分初始化 RAM 的第 6 个事件核对 `lost=16, gained=1, changed=8`，恢复预期后通过。

有 LLVM 21 时可另测适用的两态隐式沿路径：

```sh
LLVM_CONFIG=llvm-config-21 cargo test --locked --features llvm-orc --test native_contracts replacements_count_as_old_deliveries_and_new_acceptances
```

该测试比较解释与 ORC 的完整轨迹摘要和计数；显式多钟事件仍由解释器执行。

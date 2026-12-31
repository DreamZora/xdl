# 44c · 同名库的绑定顺序与增量恢复

**已修复一个会拒绝合法工程的缺陷。** 两个库都声明 `library Math`，各自导出 `Cell`。给第一份库绑定逻辑键的 `import` 恰好在第二份库的成员中。此前仅交换顶层两行导入就会改变编译成败。修复沿用[既有的名字规则](logical-libraries.md#名字身份与边界)，没有改变 Xumi 语法、硬件行为或可见性。

## 为什么旧版会漏读

[七文件用例](../experiments/stage44c/fixture/Top.xum)只有一路输入和两路输出。顶层直接调用第一份库，又通过 Host.Wrap 调用第二份库。第二份库的 [WrapCell](../experiments/stage44c/fixture/WrapCell.xum) 写 `import common.src as First`，实际指向第一份库。两个调用共用定义 `common$src$$Cell`，第二份库自身是 `Math$$Cell`。

| 顶层源码顺序 | 修复前从顶层加载 | 修复后 |
| --- | --- | --- |
| Host、Math | 只收集 6 份源码。漏掉 WrapCell，报 `second.xum` 第 1 行第 9 列 `E_LIBRARY` | 7 份，两个输入均通过 |
| Math、Host | 7 份，两个输入均通过 | 7 份，两个输入均通过 |

旧加载器把同名索引的后续成员推迟到发现消歧键之后读取。该键偏偏来自被推迟的成员。[修复 58ad454](../src/project/imports.rs)以逻辑路径去重，依次读取实际引用的索引和成员头，最后统一检查名字、公开性和环。未引用的映射仍不读取。导入图不完整时，实际缺件可能早于重名错误被发现。命令行和 V1 在展开前检查物理文件身份，遇到指回原目录的符号链接在首次重复即停止。纯内存加载不访问主机，使用文件系统回调的宿主也要按身份拒绝别名。

## 验证结果

- [Rust 回归](../tests/library_regressions.rs)逐步对照完整预载的冷构建与实际加载的常驻构建。仅交换顺序时只重建 Top，另三个定义仍是原对象。修改共享叶行为后四个定义都重建。去掉消歧、制造真环、声明名错配、调用私有成员均与冷侧诊断一致，恢复后无重建。
- [工程与会话](../experiments/stage44c/test_imports.py)逐项对比冷构建和磁盘缓存的产物、报告与向量。仅改叶实现时，旧锁拒绝。主动更新锁又因向量不符失败，磁盘锁和缓存内容保持不变。同步更新独立预期后可重建并命中，切回旧版也命中。V1 缺失映射时指向 WrapCell 第 1 行，失败包收齐 7 个文件，删掉目录后仍能重放。下一次正常请求复用原仿真计划。
- 原始 SV、Verilog 以及两份 RTLIL 的 Verilog 视图各做一次综合前和一次通用综合后回放。[测试台](../experiments/stage44c/bench.sv)独立核对 `{direct, via}` 在输入 0、1 时分别为 `10`、`01`，8 次均通过。这里只验证组合电路的绑定和输出，没有器件时序或吞吐结论。
- Linux 上用 Rust 1.99.0、Python 3.14.4、Yosys 0.52 和 Icarus 12.0。下列七个 Rust 测试目标共 44 项，Python 四组分别 4、16、13、16 项，均通过，无跳过。

## 从仓库根复测

```sh
export CARGO_TARGET_DIR="$PWD/target/p44c"
cargo test --locked --test library_regressions --test logical_libraries --test logical_session \
  --test source_libraries --test import_session --test replay_bundle --test project_cache
cargo build --release --locked --bin xumi
export XUMI_COMPILER="$CARGO_TARGET_DIR/release/xumi"
( cd experiments/stage44c/fixture && "$XUMI_COMPILER" Top.xum --library common.src=first.xum --sim both.jsonl )
for suite in stage44c logical_project import_project stage14; do
    python3 -m unittest discover -s "experiments/$suite" -t .
done
```

完整回归沿用[工程依赖和时序模型](logical-project.md#实测与复现)。短测只需编译器和上述 `--sim` 命令。最早的失败可在包含用例、修复前的 `85c6321` 复现。

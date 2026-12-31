# 独立复测扩展包任务

从仓库根目录运行。普通使用只需要 `xumi`；第二个任务另需显式 Icarus 工具，见[制锁和运行示例](../../docs/stage-133-packages.md)。

```sh
cargo test --locked --test extension_tasks
cargo build --release --locked --bin xumi
python3 -m experiments.stage133packages target/release/xumi "$(command -v iverilog)" "$(command -v vvp)"
```

[宿主验收器](__main__.py)使用 Python 3.11+ 读取旧清单作为独立对照，依赖 Linux x86-64、用户命名空间、bubblewrap、ldd 及 Debian 布局的 Icarus。复用[绑定测试的隔离器](../stage133bind/sandbox.py)，断网并清空环境。先只挂载 `xumi`、临时工程、运行库、procfs 和设备节点，核对锁与解释结果；再挂载 Icarus、插件和 Icarus 内部管道所需的 `/bin/sh`。

拒绝未授权的任务、缺少工具和被篡改的包。在 [mask.xum](mask.xum) 临时副本中把异或改成或，要求 [RTL 实测](recipe/test.v) 在第 2 行报错，且不留下交付目录。恢复后在相同路径重新执行，确认解释器任务和 Icarus 任务的 Verilog 相同，四个输入的输出与[独立预期](recipe/truth.txt)逐字节一致。

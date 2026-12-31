# 原生工程的锁、缓存和隔离回放

从仓库根运行。用户的[直接操作](../../docs/stage-131-project.md)只需要 `xumi` 和工程输入。以下命令是开发端验收，Linux x86-64 宿主需 Rust、Python 3.11+ 和允许启用用户命名空间的 bubblewrap。

```sh
cargo test --locked --test native_project --test project_targets
cargo build --release --locked
python3 -m experiments.stage131project.accept target/release/xumi
```

也可传本次构建的其他程序路径。全静态程序加 `--static`，不挂载运行库。默认只挂载基本动态运行库、程序和当次工程临时目录；断网、清空环境，不挂载仓库或 Python。宿主用旧工程驱动核对相同输入与原报告字段，隔离程序不用旧工具产生的文件。

- [采样](../stage86projects/workspace/xumi.toml)：从现有锁开始。增加阈值、反压和替换激励，比较五种输出。检验单元选择、跨进程复用、错镜像、歧义根和换库后的重建范围；失配必须保留原锁和缓存，恢复后与无缓存构建一致。
- [流水](../../examples/stage10/xumi.toml)：直接读原始目标声明并写锁，以显式时钟检查无复位初态（6 个事件）及停顿（11 个事件）。修改工具链的额外约束文件必须使锁失效，恢复后重放。
- [乘法](../stage54perf/fixture.py)：使用带空格的显式目录、根扩展别名和传递私有包。外部调用者越过根扩展直接导入其私有依赖时须报 `E_EXTENSION`，改回后原锁仍可用。

另查串口工程的两种 RTL 各自能否按原语言模式解析（宿主需 Icarus）：

```sh
target/release/xumi project experiments/stage14/xumi.toml --locked --emit sv > target/uart.sv
iverilog -g2012 -t null -s RoundRobinTx target/uart.sv
target/release/xumi project experiments/stage14/xumi.toml --locked --emit v > target/uart.v
iverilog -g2001 -t null -s RoundRobinTx target/uart.v
```

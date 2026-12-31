# 原生寄存器表复测

从仓库根运行：

```sh
cargo test --locked --test regmap_cli
cargo build --release --locked
python3 -m experiments.stage131regmap target/release/xumi
```

第一条是独立的 Rust CLI 回归。最后一条是[宿主验收](./__main__.py)，需 Linux x86-64、Bubblewrap、Python 3.11+、GCC/G++、Rust、Yosys、Icarus 和 vvp。写入失败用例要求临时文件系统的单个文件名上限为 255 字节。

- 在断网、空环境的命名空间内只挂载候选程序、系统运行库、输入表及可写输出区。先制造重叠，再让第五个文件名超限，排除残留文件，恢复后生成。非空目录拒绝重复写入。
- 再把实际五个产物只读挂载给同一程序，执行自检及采集器的独立激励。宿主机在另一个目录中生成旧版参考并逐文件比较。Python 参考文件不作为原生输入。
- 使用原生输出运行[原有主机程序和协议消费者](../stage123/README.md)，检查编译后的软件访问、引脚时序和四种输出综合前后的行为；对仪表另做三种注错和恢复。

命令向标准输出写 JSON，见[操作与本次结果](../../docs/stage-131-regmap.md#迁移验收)。生成和仿真只需 `xumi regmap 表.toml --out 目录` 和 `xumi 模块.xum --sim 模块.jsonl`。

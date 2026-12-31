# 在本地复现电路检查

在 Linux x86-64 仓库根运行。宿主需 Python 3.11+、bubblewrap、Icarus Verilog、vvp 和 Yosys，保留完整 Git 历史以读取独立引脚契约。Ubuntu 26.04 的软件包为 `bubblewrap iverilog yosys`。

```sh
cargo build --release --locked --bin xdl
x=target/release/xdl
python3 -B .github/tests/examples.py "$x"
sh .agents/skills/xdl/scripts/check-examples.sh "$x" stdlib
python3 -B -m experiments.stage5.check_extra --compiler "$x"
python3 -B -m experiments.stage8a.small --compiler "$x"
```

- [工程回放](examples.py)只在宿主读取清单和核对执行计数。每次启动的隔离环境仅有待测程序、系统运行库和只读的 `examples/`、`extensions/`、`stdlib/`；没有 Python、PATH 或网络。系统须允许 bubblewrap 创建用户命名空间。
- 自动发现[示例工程](../../examples/README.md)并运行全部配置；有同名锁则验锁。当前 70 个工程、181 种配置、15,762 行自检，另有两个包只编译。新增显式时钟工程时在脚本中登记事件模式。调整覆盖下限前先查清删掉的用例。
- [技能检查](../../.agents/skills/xdl/scripts/check-examples.sh)验证内联示例、八个工程、故障定位和恢复。可指定带 LLVM 的程序并在末尾加 `orc`。
- 后两条命令分别对照双 RTL 和两种直接网表。使用的是当前电路，原始设计只提供端口、时钟和状态预算。实际比对 14 个电路的 36 组配置及嵌套位宽探针。

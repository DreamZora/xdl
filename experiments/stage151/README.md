# 可选协议和互连

从仓库根运行。先看[两个窗口](fabric/README.md)、[多 ID 突发读写](burst/README.md)、[AHB-Lite 至 APB 桥](bridge/README.md)或[双读完成观察器](tap/README.md)。各目录的短例只需 `xumi`、列出的显式库根及数据文件。协议相关模块不进入标准库。

主机复验另需 Python 3.11+、Linux bubblewrap、Yosys 0.52 与 Icarus 12.0。用普通程序与静态 LLVM ORC 程序各一份。观察器的接线合同需要第 150 阶段或更新的普通程序，并加载第 148 阶段的冻结试用库。若只验仿真，在命令后加 `--simulation-only`。各命令失败即非零退出。

```sh
set -e
x=target/release/xumi
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
for case in fabric burst bridge tap; do
    python3 -m "experiments.stage151.$case" "$x" --jit "$jit"
done
```

[结果与覆盖范围](../../docs/stage-151.md)按实际调用的总线和模型分别记录。短例、注错与大规模回放使用同一模块，只有测试输入和预期由主机生成。

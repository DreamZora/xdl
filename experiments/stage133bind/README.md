# 在隔离环境交付和回放 Bank

从仓库根目录执行。需要 Linux x86-64、可用的用户命名空间、bubblewrap、ldd 和按 Debian 目录布局安装的 Icarus（包括 `lib/x86_64-linux-gnu/ivl`）。Python 3.10+ 仅在宿主编排验收。

```sh
cargo build --release --locked --bin xumi
python3 -m experiments.stage133bind target/release/xumi "$(command -v iverilog)" "$(command -v vvp)"
```

[隔离器](sandbox.py)清空环境、断网，只挂载实际 `xumi`、临时工程和运行库。先用[本地扩展包](../../examples/stage54bind/local/package.toml)执行 `xumi bind Bank.xum --extension local --device lab --out static`。不提供 EDA，此时报告应为 `not_run`。随后显式加入 `--verify --iverilog /usr/bin/iverilog --vvp /usr/bin/vvp`，挂载独立工具、插件和 Icarus 内部管道所需的 `/bin/sh`。

[验收](__main__.py)分别翻转寄存器的采样沿、交换组合门的两个输入位，要求 `E_SIM` 给出实例和首差：写入 1 的第 3 号组合上，寄存器仍为 0；只有低位有效的第 1 号组合上，门输出误为 1。没有 Icarus 时请求回放应报 `E_TOOL`。每种失败都不留下交付目录。恢复后复用同一输出路径，核对三个实例的逻辑与物理引脚位置、模型副本、包锁和四份 RTL。每种 RTL 都要通过 16 组寄存器转移和 4 组组合输入；另将交付的逻辑和物理顶层分别按 Verilog 2005 与 SystemVerilog 2012 回放，对照[四拍独立预期](../../examples/stage54bind/short.jsonl)逐项核对 3 次沿前与 4 次沿后的两路状态、授权及乘积。

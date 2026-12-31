# 存储端口合同复测

从仓库根运行。用户只需原生 `xumi` 和显式输入；[合同格式与诊断](../../../docs/stage-132-contract.md)给出故障示例。

```sh
cargo build --locked --release
xumi=target/release/xumi
d=experiments/stage132
"$xumi" memory "$d/routing.xum" --library-root "$d/lib" --library-root stdlib --check "$d/contract/routing.json"
"$xumi" memory "$d/coefficients.xum" --check "$d/contract/coefficients.json"
```

两份[路由](routing.json)与[滤波](coefficients.json)合同各覆盖一个存储体。预期分别是同钟读新、独立时钟下降沿读；两者都有逐位掩码和补码字段。

```sh
cargo test --locked --test memory_contract --test storage_ports --test storage_front
python3 -m experiments.stage132.contract "$xumi"
```

第二条是宿主编排，需要 Linux、bubblewrap 和 Python 3.11+。检查静态程序时在命令末尾加 `--static`，不挂载基础动态库。隔离环境只给程序提供示例、合同、轨迹和显式库根。在临时副本上分别改变读新策略、去掉写掩码、改变补码字段类型，以及改变读沿、写复位极性、同宽字段顺序。每次检查退出码 2、字段、路径和源码行，再恢复原报告。另测漏列、重复路径和纠正，最后核对[路由表六拍](../routing.jsonl)。

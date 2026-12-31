# 路线与标记的整体值复测

从仓库根用已构建的原生程序读入两个位置。低六位是位置 0，高六位是位置 1：

```sh
d=experiments/stage137valuehold
target/release/xumi "$d/whole/routes.xum" --sim "$d/routes.jsonl"
```

前九拍包括补码负值、两次写入、暂停、单项擦除与整表清零，末行应为 `checked: 9`。直接修改 [whole/routes.xum](whole/routes.xum) 的解码目标为 `Copy`，下一行混合选择时应被拒绝。另见[显式对照](plain/routes.xum)。

完整的开发验收需要 Linux x86-64、Python 3.10+、bubblewrap、Icarus Verilog / vvp 和 Yosys：

```sh
python3 -m experiments.stage137valuehold target/release/xumi --verify
```

去掉 `--verify` 输出新的 JSON。宿主驱动从 [oracle.py](oracle.py) 生成输入与预期。在隔离目录内运行 `xumi --session-v1`，仅提供二进制、基础运行库、设计和输入；另由宿主对四种输出逐项综合、回放。核对[结果](results.json)时使用与[报告](../../docs/stage-137-value-hold.md)一致的 EDA 工具版本，综合成本可能随版本变化。

[双声道](edit/task.md)与[标记撤销](badge/task.md)的两种写法各有一份首稿，分别保留在 [explicit](answers/explicit/) 和 [whole](answers/whole/)。复跑不会增加参与者或独立回答数。

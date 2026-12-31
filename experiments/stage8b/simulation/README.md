# 8b.3 Rust 存储仿真

从仓库根运行。需要 Python 3.10+ 和 Rust。短测挑选 W=8、D=3 的三种 RAM 和 FIFO，也执行下述定向检查。单测离线重建 66 组输入和预期，核对归档中的样本数、内容摘要、隐式沿拒绝位置和故障表。

```sh
python3 -m unittest discover -s experiments/stage8b/simulation -t .
cargo build --locked --release --bin xumi
python3 -m experiments.stage8b.simulation --quick
```

全测去掉 `--quick`。如需核对 ORC 的支持边界，按 [7d.3](../../stage7d/README.md#7d3-进程内-orc) 准备 LLVM 21，使用独立构建目录，确保动态加载器能找到共享库。回放时子进程的 PATH 为空。省略 `--orc` 会明确列为未测。

```sh
cargo build --locked --release --bin xumi --features llvm-orc --target-dir target/8b-orc
python3 -m experiments.stage8b.simulation --compiler target/release/xumi \
  --orc target/8b-orc/release/xumi --json target/8b-simulation.json
diff -u experiments/stage8b/simulation/results.json target/8b-simulation.json
```

[本次报告](results.json)记录两份程序的 SHA-256。每组的 `corpus_sha256` 来自 [8b.1 独立预期](../storage/oracle.py)构造的源码、参数、输入和预期，`known_bits_sha256` 来自逐位模式的完整上升沿回包，含末行。更换构建后分开检查程序摘要变化和回包差异。报告只在所有检查通过、两份程序均未中途变化时写出。

## 核对内容与结果

候选只接收 `inputs`，每个时钟周期依次输入低、高两个电平，批量大小 31 使同一拍的两次观测也能跨批。核对事件序号、完整端口集合、位宽、返回行数和末行实际引擎。未知位必须在 `value` 中为零，`known` 的 1 表示对应位已知。默认事件输出另跑一次，部分未知和全未知都应得到整口 `null`。

| 路径 | 实测 |
| --- | --- |
| 上升沿 45 组 RAM 和 21 组 FIFO | 12,621 拍，每种事件格式 25,242 行观测。沿前 12,570 次、沿后 12,621 次有判值依据。同步读和 FIFO 的首个沿前只查格式。RAM 沿后 154 次部分未知、75 次全未知 |
| 隐式沿 `--sim` | FIFO 7,230 拍全部比对。组合读在第 1 拍、同步读在第 2 拍首次读出未知，45 组均报 `E_UNINITIALIZED`，核对失败前的所有完整样本 |
| 显式请求 LLVM ORC | 66 组均在输出样本前针对内存 `cells` 返回 `E_TARGET`，仅计拒绝检查 |
| [八个故障](../storage/__main__.py) | 同址读写、掩码、保持、越界别名、复位、满队列、旁路、回绕的首次差异均符合原表的拍号、沿前后、端口和逐位结果 |

额外检查与 66 组分开计数。

- 将短测四组改为下降沿，依次输入高、低电平，逐位比较 660 拍。
- W=8、D=3 的组合读另加取位、切片、拼接和条件选择，核对 114 拍。未知选择位在 15 和 7 之间只让第 3 位未知，得到 `value=7`、`known=247`。两份同特化的同步读实例用不同写数据和掩码再跑 114 拍，逐口比对独立状态。
- 第一次有效写只更新偶数位。显式事件读到 `value=85`、`known=85`，隐式沿第 2 拍拒绝。另一例用未知位参与写使能，复位和关闭写入时可继续，到事件 6 拒绝并保留前五条回包。
- 同址新字模式另测 64、65、128、129 位，每组 114 拍，检查两种事件格式和隐式沿拒绝位置。四组仅运行解释器。

此处验证可观察行为。[阶段计划](../../../docs/stage-8b.md)中的内核耗时、其他输出和整机验收另计。

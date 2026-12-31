# 未保存修改的独立回放

用[四文件雨量工程](rain/xumi.toml)检查错误位置、修改影响和恢复，用[停车场出票任务](edit/task.md)检查评审和修复。场景见[预登记](../../engineering/README.md)，结论见[第 124 阶段独立验证](../../../docs/stage-124-hold.md)。

从仓库根运行，需要 Python 3.11+、Icarus（含 vvp）、Yosys 和支持 `xumi diff` 的程序。命令只在临时副本中编辑工程：

```sh
cargo build --release --locked --bin xumi
python3 -m experiments.stage124.hold target/release/xumi > target/stage124-hold.json
diff -u experiments/stage124/hold/results.json target/stage124-hold.json
```

- [编辑器客户端](editor.py)启动真实 stdio 服务，使用 `--compiler-session persistent` 和工程清单。每次修改核对版本、错误范围、调用位置，以及对旧版本请求的拒绝。差异的两侧按各自源码行列检查。
- [逐拍参考](fixtures.py)独立保存读数历史和出票次数。[回放](checks.py)比较常驻 V1 覆盖层和落盘新进程，核对签名、IR、netmap、四格式和解释轨迹。每种电路再分别经 Icarus 与 Yosys 验证四种输出综合前后行为；面积和组合级数按 `synth -flatten -noabc` 后的单比特通用单元统计。
- [配对评分](judging.py)重建两个检查报告。归档时只将临时工作区路径和 URI 前缀归一到 `/project`。两份首稿均在原样保留后才运行[公开样例](edit/public.jsonl)，通过即收卷。隐藏验收另查评审答案、状态路径、独立计数和综合结果。重放不增加作答样本。

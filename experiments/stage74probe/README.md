# 74 预解码仿真与构建分段判据

只在显式指定的工作副本上构建诊断探针。原始编译器源码保持不变。插桩位置必须唯一，不能静默跳过。按同一份绝对路径清单、同一完整检查输入对照每个版本的原生 CLI，要求逐字节相同，包括最后的引擎和检查行数。

- [7d 十组](../stage7d/cases.py)使用原始全程和冻结摘要，[四个系统](../stage74systems/)使用独立的 2,048 行前缀。隐式沿序列必须包含每个实际存在的沿前值，组合电路没有沿前值。R8 每行推进一个显式事件，不能换成隐式步进。当前 14 组的输出都应全已知，遇到未知值拒绝。
- 输入为 `stage74 case.json checked.jsonl`，清单字段为 `top`、`libs`、`params`、`images` 和 `events`。源码与镜像逐项显式给出。成功时 stdout 只发 CLI 格式的完整 JSONL，stderr 只发一行纳秒整数报告。错误预期、缺沿前值、错误输入或空轨迹不得产生成功记录。
- `read_ns` 包含清单、源码、镜像和向量读取。`build_ns` 包含项目构建。其内部另量 `parse_ns` 的首次语法解析、`specialize_ns` 的进入定义和参数特化（扣除其中的解析）、`graph_ns` 的定义收尾和连接检查。三项不能与总构建时间重复相加，其余开销包括文件索引、遍历和时序检查。
- `plan_ns` 包含展开仿真模型，`decode_ns` 解码全部向量，`init_ns` 包含首次惰性指令编译与状态初始化，`kernel_ns` 包含执行和完整采样，`check_ns` 比对预期，`encode_ns` 生成全部回复，`write_ns` 写入并冲刷标准输出。检查及编码遵循既有预解码探针，不能用其分段开销推断流式 CLI 的具体开销。默认值取舍以未插桩实测为准。

## 从仓库根复测

使用与正式构建相同的 Rust 工具链、Cargo 依赖与默认特性。准备 Python 3.11+，`src` 指定含 Cargo.toml、Cargo.lock、build.rs 和 src/ 的可信源码根，`dest` 选尚不存在的目录，`compiler` 指向同版无插桩程序。

```sh
python3 -m unittest discover -s experiments/stage74probe -t .
python3 -m experiments.stage74probe --srcdir "$src" --out "$dest"
python3 -m experiments.stage74probe.verify --compiler "$compiler" --probe "$dest/release/examples/stage74"
```

输出目录包含 `snapshot` 工作副本和 `probe.json`。后者保留源码、诊断工具及注入前后文件摘要。所有版本复用当前实验的 [Rust 入口](../../examples/stage74.rs)与 [7d 采样辅助](../../examples/profile_replay/common.rs)。直接在原目录构建的同名 example 没有计数器，拒绝发出测量结果。

`verify` 核对两程序整条输出和 12 个非零整数分段，检查构建三项合计不超过总构建时间。另对所有工程改首行预期，对每个有沿前观察的工程删除第二行的沿前值，均应拒绝。由于探针先采样全程再检查，错误时不发部分成功结果。实际交互首差之前的输出与退出码单独用[系统复测](../stage74systems/README.md)检查。

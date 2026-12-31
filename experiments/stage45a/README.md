# 45a　F15 新一轮预登记

本轮采用现有隔离候选，不修改编译器。冻结 `4e1e630c` 的
`experimental-local-types` 与同修订关闭特性的程序。题目未用于 12c
或此前的局部类型设计。本轮先登记任务与门槛，再公开源码、输入与故障。
登记时间晚于历史候选的实现，不追认历史轮次，也不将公开后重复运行算成新迁移。
若需更改语义或编译器才能通过，记录首次失败，本题转为回归。

## 未见工程

两路独立数字输入，分别判断正负电平连续满足的样本数，提供动态快慢档、
暂停、同步复位、稳定电平与变化脉冲。检验参数化宽度下的嵌套常量选择。
已经同步的数字样本为输入，不涉及引脚亚稳态。普通写法和局部类型写法
共用上层，其余结构不变。使用默认版运行普通写法，再用隔离版交叉运行两种。
禁止按本题调整前端。

- 同拍检查两通道。正向独立模型只依据有效样本和事件，不读取 IR 与 RTL。
  要覆盖阈值前后、反向抖动、暂停和切档、同时和单独触发、复位打断以及
  8 到 9 位跨档。故意引入过早或过晚的判定，两种写法须在同一观察点报错。
- 冻结配置下，核对解释器、可用的 ORC 和四种输出综合前后的沿前与沿后。
  记录手写量、硬件图、状态、实际映射资源和不能覆盖的路径。
  额外状态或新增拍延迟均判失败，逻辑规模变化必须分析。
- 另设最小探针，区分结果上下文和操作数类型，检查旧写法兼容、标注范围、
  `bit` 与 `uint[1]`、无目标分支、参数改宽以及非法标注的错误码和源区间。
  单次迁移只证明可表达性，独立 AI 修改另行安排。

## 从仓库根复测

离线复核用 Python 3.10+。检查脚本会重建全部刺激和沿前、沿后观察的摘要，
再核对故障、产物、资源、时序与样本覆盖。重新跑硬件才能复验归档值。

```sh
python3 -m unittest discover -s experiments/stage45a -t .
python3 -m experiments.stage45a.measure --summary
```

重建需 Linux、Git、Rust、LLVM 21、Icarus 12 及[阶段 11 工具](../../docs/stage-11.md)。
调用 `stage11.flow.tools` 检查 HX1K 数据库、原语模型与工具版本。
重定位的工具包需先设好 `XUMI_ICE_ROOT` 和 `PATH`。本次本机从
`. target/p38/env.sh` 装入环境。仅用 target 下的独立临时目录构建冻结修订。

```bash
set -eu
export LLVM_CONFIG=llvm-config-21
mkdir -p target
base=$(mktemp -d "$PWD/target/p45a.XXXXXXXX")
export CARGO_TARGET_DIR="$base"
mkdir "$base/source"
git archive 4e1e630c Cargo.toml Cargo.lock build.rs src tests examples stdlib \
    experiments/round3/scaling/Strip.xum | tar -x -C "$base/source"
for feature in '' experimental-local-types experimental-local-types,llvm-orc; do
    cargo build --manifest-path "$base/source/Cargo.toml" --locked --release \
        --bin xumi --features "$feature"
    cp "$base/release/xumi" "$base/${feature:-plain}"
    cargo test --manifest-path "$base/source/Cargo.toml" --locked --release \
        --test local_types --features "$feature"
done
python3 -m experiments.stage45a.front --base "$base" --compare
python3 -m experiments.stage45a --base "$base" --compare --jobs 3
python3 -m experiments.stage45a.measure --base "$base"
```

工作目录下的 `front.json`、`run-*/results.json`、`samples.csv` 分开生成。
`--compare` 对比探针或完整硬件结果。重建时编译器哈希变化会提示，
仍检查源、IR 统计、产物和轨迹摘要、外部工具、资源与全部布线值。
独立计时不要求重现旧耗时。结果与未测项见[阶段 45a](../../docs/stage-45a.md)。

# 直接实现的独立修改预登记

候选固定为 `c8ac4ade` 的[单根副本](../__init__.py)。沿用[上一轮预算和判据](../../stage80fourth/README.md)，另写[起点](start)与[新题](TASK.md)。两题分别改变路数和字宽、保留下标宽度但改变非法编码集合。四个不继承上下文的新会话按[登记顺序](./__init__.py)发出，选择题库组先，译码题显式组先。相同默认设置、同一公开题面、一次首稿，失败仅给首错再修一次。保留失败与超时，无法观测的指标不估计。统一指令如下，仅替换 NAME 和 STYLE。

> 独立修改 XDL。题目 NAME，写法 STYLE。请勿委派。仅可从仓库根运行 git status -sb，再读 experiments/stage80direct/edits/TASK.md 和 experiments/stage80direct/edits/start/STYLE/NAME.xdl。不得读其它资料、其它会话或自行编译。将完整首稿一次写入 experiments/stage80direct/edits/first/STYLE/NAME.xdl，不再修改，不提交。简述改动与非法下标处理。

组织者封存首稿后统一验收。旧答案不参与。对起点与首稿复用[逐位预期、输入生成与旁路](../../stage80fourth/__init__.py)，参数见[本轮登记](./__init__.py)。检查签名和实际库绑定、误改、全已知双引擎、含 X 解释器、双 RTL 和两级 RTLIL 综合前后，逐项保留组合单元、深度和触发器数。额外 X、错误确定位、错根或有状态均失败。首稿另强制 valid 恒真，检查首个非法下标的诊断和撤回恢复。

## 从仓库根复测

需要[首轮实包、ORC 和 EDA 环境](../../stage80select/README.md#从仓库根复核)。新建临时库时逐文件检查 `stdlib` 摘要，运行时只给候选根。无需修改解包目录。离线单测检查来源与同版工具、独立预期和八份组合成本。

```sh
set -eu
python3 -m unittest discover -s experiments/stage80direct/edits -t .
build=target/p83build/one
python3 -m experiments.stage80direct.edits --compiler "$build/dist/kit/xdl" \
    --orc "$build/jit/release/xdl" > target/edits.json
cmp experiments/stage80direct/edits/results.json target/edits.json
```

[结果](results.json)中 start 是起点，first 是未修订的答卷。injected 指临时修改 valid 后的诊断，与答卷首次验收分开。[修改与成本报告](../../../docs/stage-80edits.md)按题比较。

# 45hold　F15 默认候选的独立保留工程

**第三轮通过一次。** 默认候选 `abea642` 在新的双位数码管扫描工程上直接接受局部类型标注。首次源码没有修改，编译器和语义没有调整。所有输入、反例和判据在候选修订冻结前封存。保留普通写法的兼容性。结论限于[四轮验证第三轮](circuit-validation.md#四轮验证与收录条件)的这份默认候选，不倒推[45a](stage-45a.md)和历史实验开关已提前登记。该题现已公开，之后只能用作回归。

## 登记与首次执行

主持任务的独立代理未参与 F15 语法和编译器设计。在设计者冻结正式默认候选前，主持人将完整合同、独立期望、输入生成器和注入规则保存在构建目录，仅登记题材、判据摘要及文件清单的 SHA-256。该安排依赖工作分工和版本历史，共享工作区没有提供访问隔离或额外的保密证明。

| 按先后顺序 | 提交与可查内容 |
| --- | --- |
| 登记 | `43a38db` 只含[登记摘要](../experiments/stage45hold/README.md)，不含输入和注入点 |
| 默认候选冻结 | `abea642` 默认启用 `local-types`，同修订可关闭默认特性 |
| 解封 | `18ae7af` 公开[完整合同](../experiments/stage45hold/contract.md)、[独立预期](../experiments/stage45hold/oracle.py)与[摘要清单](../experiments/stage45hold/SHA256SUMS)，与登记值一致 |
| 写作与首试 | `a962ea2` 在首次编译前保存[原写法](../experiments/stage45hold/baseline/HexScan.xum)和[标注版](../experiments/stage45hold/typed/HexScan.xum)。`714a7e5` 保存[首试记录](../experiments/stage45hold/first.json)，含命令、编译器、源码、向量和输出摘要、状态及诊断 |
| 完整回归 | `1403380` 保存[运行结果](../experiments/stage45hold/results.json)。`23c60be` 独立检查首试输入、改动范围、段码表和首差 |

首试顺序为关闭默认特性的普通版、正式默认构建的标注版、正式默认构建的普通版。三次均通过 1,812 拍，完整输出摘要相同。再用关闭特性的构建检查标注，在第 18 行第 18 列冒号处收到预定的 `E_SYNTAX`，无仿真输出。最后一项只计入拒绝验证。

## 迁移了什么

控制器接收两位十六进制数字、小数点和数位使能，允许任意时刻覆盖待显示帧。每位先预置段码、再点亮。两位共四个步进槽。低位预置沿截取旧待显示帧，同沿写入等到下一轮。暂停保持全部引脚，新写入仍可接受。同步复位取消未显示内容并熄灭输出。独立参考使用步进次数选择时间表，由字形包含的线段名称计算每位段码，未读取硬件图。复核另用十六进制查表。

需要固定宽度的两处局部值分别供八位输出拼接和数位使能使用。普通版借显示内容切片与步进状态生成定宽的零，再各在一处常量上补零。标注版删去两条额外依赖，直接给十五层常量选择的结果标上 `uint[7]`，给数位选择标上 `uint[2]`。保留有效字形、段码顺序、位选条件、寄存器和全部接线。

```xumi
let selected: uint[2] = first ? 1 : 2
```

标注无法判断常量的业务含义。七位合法上界 127 通过，替换为 128 后在第 22 行第 26 至 28 列报 `E_RANGE`。去掉结果类型且没有定宽锚点时，第 25 行第 25 列最内层问号报 `E_TYPE`。以下四种能编译的错误均须通过动态比较发现。

| 故障 | 首差拍号，从 1 开始 | 报错引脚与期望 → 实际 |
| --- | --- | --- |
| 数字 6 漏中间一段 | 3 沿后 | segments 125 → 61 |
| 两位互换 | 5 沿后 | select_digit 1 → 2 |
| 边界写入越过旧帧 | 3 沿后 | segments 125 → 239 |
| 预置低位时提早选中 | 3 沿后 | select_digit 0 → 1 |

## 验收结果

同一套 1,812 拍，含 517 次未被复位取消的写入、525 个非复位暂停拍和 7 个复位沿。定向扫描覆盖每个位置的全部十六种字形、小数点和禁用组合。首拍只看沿后，此后每拍查沿前、沿后，共 3,623 个时刻。正式解释器和另建的 `llvm-orc` 各检查普通与标注两版，关闭默认特性的解释器检查普通版。每条路径均完成正常轨迹并命中四个故障首差。

三组构建与源码组合分别产生 SV、Verilog、字级 RTLIL、位级 RTLIL，核对来源映射，使用 Icarus 12.0 和 Yosys 0.52 做通用综合前后回放。RTLIL 由 Yosys 读入，原始仿真先转写 Verilog。共 24 次完整正常回放和 96 次故障首差检查。实际首差均与冻结模型相符。新旧编译器用同一相对文件名编译普通版，IR、映射和四种生成文件逐字节一致。

| 指标 | 普通版 | 标注版 |
| --- | ---: | ---: |
| 源码字节 | 1,574 | 1,504 |
| IR 节点 | 156 | 145 |
| SV / Verilog 字节 | 2,061 / 2,758 | 1,927 / 2,506 |
| 字级 / 位级 RTLIL 字节 | 19,087 / 83,846 | 17,459 / 79,103 |
| 四种格式各自的触发器 / 组合单元 / 最长组合级数 | 26 / 144 / 24 | 26 / 144 / 24 |

通用综合使用 `synth -flatten -noabc`。移除定宽锚点减少了硬件图节点，综合后未省单元，选择链仍有组合深度。项目是否改用 ROM 或流水线应另行权衡。未评估显示设备的电气响应、组合毛刺、具体器件时序、四态未知输入、形式等价、编辑速度和独立修改成本。本次结果支持默认候选的直接可表达性与兼容性，第四轮 AI 独立修改单列。

## 从仓库根复核

离线复核需 Python 3.10+。以下命令先验证封存文件，再查 Git 先后顺序。最后的差异检查应为空。

```sh
python3 -m unittest discover -s experiments/stage45hold -t .
(cd experiments/stage45hold && sha256sum -c SHA256SUMS && sha256sum SHA256SUMS)
prev=43a38db
for rev in abea642 18ae7af a962ea2 714a7e5 1403380 23c60be
do
  git merge-base --is-ancestor "$prev" "$rev" || exit 1
  prev=$rev
done
git diff --exit-code abea642 714a7e5 -- Cargo.toml src
```

在新目录从冻结候选重建。测试代码来自解封后的工作树，编译器来自归档。需要 Rust、Linux x86-64 和 LLVM 21 共享库。完整硬件检查还需 Icarus 及 Yosys。可执行文件摘要随构建环境改变，重放不更新首试记录。

```sh
mkdir -p target
base=$(mktemp -d "$PWD/target/hold.XXXXXX")
mkdir "$base/src"
git archive abea642 | tar -x -C "$base/src"
cargo build --locked --release --manifest-path "$base/src/Cargo.toml" \
  --no-default-features --target-dir "$base/legacy"
cargo build --locked --release --manifest-path "$base/src/Cargo.toml" \
  --target-dir "$base/default"
LLVM_CONFIG=llvm-config-21 cargo build --locked --release --manifest-path "$base/src/Cargo.toml" \
  --features llvm-orc --target-dir "$base/jit"
python3 -m experiments.stage45hold --base "$base" --quick --json "$base/quick.json"
python3 -m experiments.stage45hold --base "$base" --json "$base/results.json"
```

# 共享采样级加一，但不增加状态

起点沿用[读数显示](../stage124/ports/xumi.toml)，两路各存 7 位，忙标志仅取决于当前 `first`。升级要求上升沿按模 128 加一，复位时都清零。`adjustments.jsonl` 在输入 127 与 4 时检查输出应为 0 与 5，两组激励始终检查全部引脚。调换两条输入是合法的同宽修改，但必须同时被独立接线合同和第二拍的预期捕获。两个输入相等时，只有接线合同能检出误接。

[重复存储稿](duplicate.xum)把同一个输入写入两组寄存器再作按位或，全部引脚匹配，但展开后的寄存器由 14 位增至 28 位，超过 [14 位逻辑预算](review.json)。这是综合前状态数，不推断优化后触发器。改动任一源文件、计划或预期后，旧快照均应失效；修复只需采用[单寄存器稿](add.xum)。基线程序已有逐次 `assist --sim`，尚不支持一次比较两个草稿的结构、独立接线、预算和受影响测试。

## 在仓库根预览再复核

只需要本次构建的单个 `xumi` 和下列源码与计划。不要求 Python、EDA 或 LLVM。先保存原设计报告，再将一份或多份草稿作为覆盖传入：

```sh
x=target/release/xumi
d=experiments/stage124/ports
e=experiments/stage156
w=$(mktemp -d)
"$x" assist "$d/xumi.toml" --review "$e/review.json" --path left > "$w/base.json"
"$x" assist "$d/xumi.toml" --review "$e/review.json" --path left \
  --baseline "$w/base.json" --replace "$d/sample_stage.xum=$e/add.xum"
"$x" assist "$d/xumi.toml" --review "$e/review.json" --path left \
  --baseline "$w/base.json" --replace "$d/sample_stage.xum=$e/duplicate.xum" --full
```

原始报告中的 `review.context.lines` 为去重源码行，`source_bytes` 是这些行的 UTF-8 字节数（不含换行符和 JSON）。第二条应返回 0，`review.impacted_outputs` 同时列出 left 与 right，`review.selection` 选择 adjustments 而暂时跳过 activity。第三条应返回 1：全部用例通过，但 `review.budget.violations` 中逻辑寄存器超限。修复时把最后一条改用 add.xum，保留 `--full`，仍用原报告；期望两项检查通过、没有超限。用 `--lib` 可代替工作区清单：

```sh
"$x" assist "$d/readout.xum" --lib "$d/sample_stage.xum" --lib "$d/activity.xum" \
  -P W=7 --review "$e/review.json" --path left
```

[计划](review.json)中的测试和可选的接线合同路径相对于该计划本身。每个测试有唯一的 `name`，选 `sim` 或 `events` 提供含独立预期的 JSONL；可选 `outputs` 是顶层物理输出名列表，只用于筛选，省略则始终执行。计划中的 `limits` 对应 `xumi diff` 的逻辑 `metrics` 上限。禁止直接用结构变化或筛选成功认定完整回归通过。退出 2 表示输入、草稿编译或快照有误；任何结果都不会安装或改写文件。

## 复验只读工程与旧快照

宿主为 Linux x86-64，需 Python 3.10+ 和 bubblewrap。从仓库根运行 `python3 -m experiments.stage156 "$x"`，改用静态 ORC 解包程序时追加 `--static-orc`。隔离区只挂载程序、普通版所需的基础系统库及只读的示例工程，不包含 Python 或仓库。脚本分别改变源文件、暂缓的测试、接线合同和计划，均须被旧报告拒绝，再复原全部文件并用同一份原报告验证成功。两个版本的审阅均调用原生解释器。

[报告和适用范围](../../docs/stage-156-assist.md)

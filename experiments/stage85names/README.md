# 85　保留字提示的边界

## 事前约定

[反馈 F17](../../docs/feedback-82.md) 在两种位置重现。声明处已由 [Rust 解析器](../../src/syntax/parser.rs)提示另一个名字。先触及子模块输出引用时只能看到引用处的错误。用外部只读试验对比原诊断与关联位置的提示。沿用原 Xumi 语义和协议，不扩大全局保留集。

1. **语法与诊断。** 沿用[第二轮](../round2/names/README.md)的四组绑定及两个合法跨域语句。用真实 RC2 核对首错和按原建议修复后硬件图。限定上下文与减少七个保留词的结果只在原型中核对。额外覆盖合法逻辑路径段、同名语句、未选分支、多声明、多调用、失效位置、已占用替代名和注释。
2. **实际工程。** [CORDIC](../../examples/dsp/Cordic.xum)等局部绑定保留已有建议。[配置表](../../docs/stage-82patch.md)分别重放作者首稿、已改名稿、最终初版和修改版。原首错不可覆盖。建议在副本中验证，改名后若仍有复位错误，须明确显示当前不能完成检查。不得把通过编译当成行为等价。
3. **保留工程。** 另请未看试验的执行者挑一个现有多文件工程并封存子模块输出的注错位置。实现和正反例提交后才打开该输入。使用同一个提示器，不许添加工程特例。所有成功修复与显式合法写法比较去除目标名和列偏移后的完整 IR，另核对四种产物及映射。端口名的物理变化单列。未通过时保留第一次失败。
4. **独立修改。** 对同一封存故障，分别向独立 AI 提供原诊断和附加提示。各自只交一次整份补丁，保留实际改动和验证结果。源文件、首错、顶层与时序要求相同。按位置、实际绑定、重编译和硬件输出核对。小样本只作个案，无真人参与，不推断人类效率或迭代加速。

工具只处理显式交付的单模块文件组内、唯一可定位的普通输出。遇到导入、生成、重名、未解析的端点或顶层接口变更时拒绝给出联动建议。不自动写工程、不承诺其他参数组合或工程外使用方。若定位有误、语句含义变化、硬件差异或新增的错误顺序改变，则停止推荐。即便全部通过也只评价工具试验，未验证的语法维持现状。

## 从仓库根复测

Python 3.11+，完整 Git 历史，预备[第 83 阶段的实际程序](../stage83build/README.md)和 Yosys 0.52。Linux GNU time 用于调用第 82 阶段既有回放器，本轮不取用这些计时。将 exe 指向一份解包后的静态 xumi。验收器核对已封存的程序摘要。

[保留题](hold/README.md)使用封题提交 `6f677a15` 的源码，不读取工作区示例。默认对照归档；指定 `--out` 时须提供新文件。

```sh
set -eu
python3 -m unittest discover -s experiments/stage85names -t .
python3 -m experiments.stage85names --compiler "$exe"
work=$(mktemp -d)
python3 -m experiments.stage85names --compiler "$exe" --out "$work/results.json"
cmp experiments/stage85names/results.json "$work/results.json"
```

单看第 82 阶段作者遇到的第一条错误及改名后的下一条诊断，可在同一 shell 执行以下命令。输入有错时退出码仍为 1。没有 `--apply` 选项。源文件来自受信工程。

```sh
for name in PatchTop PatchBank PatchFlow; do
    git show "75931dd7:experiments/stage82patch/initial/$name.xum" >"$work/$name.xum"
done
rc=0
python3 -m experiments.stage85names.hint --compiler "$exe" "$work/PatchTop.xum" \
    --lib "$work/PatchBank.xum" --lib "$work/PatchFlow.xum" || rc=$?
test "$rc" = 1
```

- 输入路径必须全部显式给出，基本文件名不可重复。用文件名和字节摘要标识副本，诊断列号按一基、右端开区间解释。只核当前输入组合及默认参数。
- `first` 保留静态程序在独立副本中给出的 V1 首错。已有声明提示或超出子集时返回 `reason`。对可定位的普通子模块输出，在所有文件中避开已使用的候选名，在另一个副本中编译并核对 IR 的实际实例与输出。只对成功核验的结果给出 `review`。失败时另列 `unverified` 和 `next`。不写工程，也不产生可自动应用的补丁。
- 工具依赖现有英文 E_NAME 消息，词法扫描无法代替完整的作用域分析。跨包导入、接口、记录、静态生成、其他声明种类、声明散布于多个分支及其他使用方不在支持范围。保留[原始归档](results.json)、[独立修改输入](TASK.md)及[结论](../../docs/stage-85names.md)。

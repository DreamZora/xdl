# F54 部分未知下标的有效位

[实验库](../experiments/stdlib/)中的 [XMux](../experiments/stdlib/std/XMux.xum) 和 [XOneHotDecode](../experiments/stdlib/std/XOneHotDecode.xum) 已修复。按 `--library-root experiments/stdlib` 显式选用。两个入口与私有依赖均留在实验目录，不随正式标准库安装。原 1.0.0 工程包是复现基线，内容不变。

## 判断下标是否有效

对 N 路选择，下标共有 `bits(N - 1)` 位。N 为 1 时仍有 1 位。合法零载荷要与非法选择返回的零区分。以 N=3 为例，`0x` 的两种下标均合法，`valid` 应为 1。`1x` 可能为 2 或 3，`valid` 应未知。`11` 只能为 3，`valid` 应为 0。

原实现用整个字作比较，下标中任一未知位都可能使比较结果未知。现在用[私有模块 XIndexValid](../experiments/stdlib/std/XIndexValid.xum)，按参数展开与常数上限 N−1 的逐位比较。初始设低位未越界，从最低位向上处理。上限本位为 0 时，本位为 1 或更低位已越界即越界。上限本位为 1 时，本位为 1 且低位已越界才越界。最终取反就是合法性。每步只加入一个独立的新位，逻辑与和或分别保留能单独决定结果的 0 和 1。可由所有二态补全共同确定的值因此保留。

这是一段普通组合 Xumi，零拍、无状态、无握手和额外副作用。数据与译码输出的构造不变，编译器和通用比较运算没有增加特例。两份清单都将查界模块设为私有，避免[共享实现的依赖遗漏](stage-80direct.md)。

## 已验证的范围

使用[1.0.0 安装程序和同源 ORC](../experiments/release/build.json)，直接选中实验根的 [std.coding](../experiments/stdlib/std/coding.xum) 和 [native.coding](../experiments/stdlib/native/coding.xum)。核对实例实际来源、特化参数和私有接线。下面的两组输入部分重合，两个导入键也复用了相同输入。

- [原 1.0.0 边界](../experiments/release_std/boundaries.json)覆盖 28,776 个三值地址。XMux 取 W=1、N=1～16、全零载荷。XOneHotDecode 取 N=1～64。旧程序加载旧库时各有 388 和 16,296 个确定的有效位丢失。同一程序加载新库后，全部 28,776 个有效位都与最小及最大补全地址的判断一致，包括必须保持未知的情况。此项走 std.coding。
- [两键完整回放](../experiments/f54_fix/results.json.gz)各跑 87 档。每键的 3,692 行全已知输入均与独立枚举一致，含 855 个非法下标。ORC 通过 85 档 3,596 行，另有 136 和 1,040 位两项超宽拒绝。检查五种非法参数、四个故障的首差与还原、私有成员不可导出。
- 每键 86 个硬件档、37,932 行输入，含 34,288 行部分未知。按[枚举所有地址补全的预期](../experiments/stage80select/__init__.py)逐位检查数据、独热及有效位。解释器相对[原始矩阵](../experiments/stage80select/library/results.json.gz)恢复 19,146 个确定的有效位，未新增错误确定位。双 RTL 和两级 RTLIL 经 Yosys 0.52 与 Icarus 12.0 验证，综合前后全部相符。每键 344 个格式配置中，254 个组合单元数减少，137 个最长组合路径缩短，二者均无增加，触发器均为零。
- [双入口工程锁](../experiments/f54_fix/locks.json)每键检查 256 组输入、默认和显式锁、缓存和干净构建。升级、私有成员被改、回退的 24 次拒绝均为 E_LOCK，均未修改工程和缓存。恢复文件和原锁后重现原始产物。首次验收脚本假定两键首差都为私有成员，实际 native 键按名称顺序先报告自身导出清单的摘要变化，脚本已分别核对两种位置。

这是已复现精度问题的修复。选定参数下的组合规模不能代表任意工程的面积或物理时序，未打开保留任务。延续[此前实验](stage-80direct.md)的试用决定。

## 复测

在[更名前的检出](https://github.com/DreamZora/xumi/tree/v0.1.0a1)中，从仓库根指定已解压的 1.0.0 工程包目录 `kit` 和同修订的 LLVM 21 构建 `orc`。完整复测需要 Python 3.14、Icarus、Yosys。旧库和新库应使用独立目录，每一次构建只传入相应的根。

```sh
set -eu
python3 -m unittest discover -s experiments/f54_fix -t .
"$kit/xdl" experiments/stage80select/ColdDecode.xdl --library-root experiments/stdlib \
  -P N=3 --events experiments/stage80direct/invalid.jsonl --known-bits
work=$(mktemp -d)
python3 -m experiments.f54_fix --compiler "$kit/xdl" --orc "$orc" --jobs 2 \
  --baseline "$kit/stdlib" --root experiments/stdlib --out "$work/results.json.gz"
python3 -m experiments.f54_fix.locks --compiler "$kit/xdl" \
  --baseline "$kit/stdlib" --root experiments/stdlib --out "$work/locks.json"
cmp "$work/results.json.gz" experiments/f54_fix/results.json.gz
cmp "$work/locks.json" experiments/f54_fix/locks.json
```

生产工程如需迁移，先在副本中明确替换目录、复核旧锁的差异，再生成新锁。切回时同时恢复库、工程与原锁。

## 1.0.1 实包复验

[1.0.1 回放归档](../experiments/f54_fix/results-1.0.1.json.gz)使用 `1957cad3` 的解包程序 `a6eafa8a` 和同修订另建的 ORC 程序 `5030c046`。正式工程包不含这两个组件，加载的库根依旧为仓库的 `experiments/stdlib`。控制组保留 1.0.0 发行时的未修复库。两个键各跑同样的 87 档、四种硬件输出与故障控制。[旧锁拒绝和恢复](../experiments/f54_fix/locks-1.0.1.json)使用同一份 1.0.1 正式程序重跑。原 `d01722c3` 程序的复验记录保留在提交 `29ec73a7`。V1 管道写入修复后，核对新程序摘要并完整复跑，除程序身份外各轮结果逐字段一致。没有将实验组件计入正式兼容范围。

在上面的完整复测命令中，`--compiler` 改为 1.0.1 的解包程序，`--orc` 指向配套构建，`--baseline` 保留 1.0.0 的库目录。在独立工作目录生成两份新记录，分别与 `results-1.0.1.json.gz` 和 `locks-1.0.1.json` 比对。在仓库根执行 `python3 -m unittest discover -s experiments/f54_fix -t .` 可核对两轮归档、错误程序和缺失配置等反例。

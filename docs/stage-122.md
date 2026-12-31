# 第 122 阶段　保留未知位信息的计数、优先编码与幅度

**开发版已收录 `std.coding.pop_count`、`std.coding.priority_encoder` 和 `std.numeric.magnitude`。** 需要最低有效编号时，先看 `valid`，不要把 0 当成未命中。下面的调用同时接收一个掩码和一个有符号偏移，编译时显式传 `--library-root stdlib`。

```xumi
import std.coding
import std.numeric

module probe[W: pos = 8](
    in lanes: uint[W], in delta: sint[W],
    out active: uint[$uint_bits(W)], out first: uint[$uint_bits(W - 1)],
    out found: bit, out distance: uint[W], out negative: bit
) {
    inst tally = coding.pop_count[W = W](data_in = lanes)
    inst pick = coding.priority_encoder[W = W](data_in = lanes)
    inst abs_word = numeric.magnitude[W = W](data_in = delta)
    drive active = tally.count
    drive first = pick.index
    drive found = pick.valid
    drive distance = abs_word.magnitude
    drive negative = abs_word.negative
}
```

默认 8 位时，`lanes=9` 命中第 0 和第 3 路，输出 `active=2, first=0, found=1`。同拍输入 `delta=128` 的补码位型表示 −128，输出 `distance=128, negative=1`。

## 接口与实现选择

三个普通 Xumi 组件都不增加周期、状态、时钟或存储，也没有副作用。W 为正整数，默认 8；声明的验证范围为 1～8、17、64、65、129。其余合法参数只提示。[标准库索引](../stdlib/README.md)列出正式接口。三份源码与 `c11cb008` 的[冻结实现](../experiments/stage122/lib/trial/)逐字节相同。原题仍从试用根回放，正式调用改为导入 `std.coding` 和 `std.numeric`。

| 组件 | 输入 → 输出 | 规则与取舍 |
| --- | --- | --- |
| [pop_count](../stdlib/std/pop_count.xum) | `data_in: uint[W]` → `count: uint[$uint_bits(W)]` | W 个叶子、W−1 个加法节点。每个加法节点按三输入多数决计算进位，即使一个输入未知，另两个相同时仍能决定进位。全一时输出 W。只需判空时直接与零比较 |
| [priority_encoder](../stdlib/std/priority_encoder.xum) | `data_in: uint[W]` → `index: uint[$uint_bits(W - 1)]`、`valid: bit` | 多热时选最低置位。全零时输出 0 和无效。完全二叉树的叶节点按物理顺序排列，输入长度不是二次幂时从最左叶开始分配位编号。固定优先级，没有轮转、公平性或跨拍锁定 |
| [magnitude](../stdlib/std/magnitude.xum) | `data_in: sint[W]` → `magnitude: uint[W]`、`negative: bit` | 负数仅翻转最低置位以上的位。幅度的最高位单独检查最小负数。W=1 时 −1 的幅度是 1；不要把幅度重新解释为同宽有符号数 |

首次编译把树节点的编号命名为保留字 `pos`，报 `E_NAME`。冻结前改为 `rank`，未新增保留字。模块用普通展开与逐位逻辑实现，不涉及核心特判。

## 64 位跨到 65 位

[旧写法](../experiments/stage122/previous/monitor.xum)采用第 110 阶段的宽加计数和尾随零计数，后者另接非零检测并把无效结果归零，保留相同的选中编号与有效信号；幅度由第 97 阶段的无符号输入模块按补码解释。[新写法](../experiments/stage122/monitor.xum)逐项替换这三种操作。表中每次只把一项结果接到顶层，再从 SV 做 Yosys `synth -flatten -noabc`。数字为组合单元数 / 最长组合级数，全部 0 个触发器。

| W | 置位计数：旧 → 新 | 优先编号：旧 → 新 | 幅度：旧 → 新 |
| ---: | ---: | ---: | ---: |
| 8 | 26/11 → 38/8 | 21/8 → 21/4 | 30/7 → 23/5 |
| 64 | 311/26 → 468/20 | 164/23 → 189/7 | 304/13 → 312/8 |
| 65 | 369/25 → 481/23 | 262/30 → 239/8 | 313/13 → 320/8 |
| 129 | 827/30 → 989/27 | 519/38 → 479/9 | 632/15 → 704/9 |

**按使用场景选择计数器。** 65 位的计数多 112 个通用单元，只缩短 2 级；面积敏感且无需更精确的未知位传播时，可保留[宽加树](../experiments/stage110/bits/lib/counts/pop_count.xum)。优先编号单独暴露最低编号和有效位，不需要同时计算前导零。这里的结果不代表器件频率或实际封装面积。

[逐位核对](../experiments/stage122/results.json)共 12 档 12,149 组输入，含 10,422 组有未知位的输入。1～8 位穷举 0、1、X；大位宽测边界、单热点、多热、固定种子的随机输入及各位置单独未知。解释器和四格式综合前后分别与所有二态补全的逐位共识对照。两种实现都没有错误确定位。新写法在九条路径中，各配置的保守未知位数一致，仍有以下取舍：

- 8 位输入 `0000000x` 的置位数只可能为 0 或 1。旧解释结果为 `xxxx`，新版为 `000x`。同档全部输入中，仍能确定却被置为 X 的计数位从 8,418 降到 6,408；65 位从 1,420 降到 384。这里统计输出位，不是错误样本数。
- 65 位编号的保守未知位从 454 降到 334，不能把每个编号位都当成确定值。全部样本的 `valid`、方向和新幅度都与共识一致。
- 3 位时，计数和编号都是两位，互换后编译仍通过；输入 1 即报首差。若由编号非零推断有效，同样在输入 1 失败。将原始位型误作幅度，在输入 5（−3）首次不符。恢复后分别通过 8 组。

## 四轮证据与使用成本

1. 上述组件实测为 `a3a0ccc4`，编译器基线 `90e451d3`。在[编辑回放](../experiments/stage122/edits/README.md)中，24 项变更和恢复逐项比较常驻与干净构建。改一个叶模块仅重建该叶和顶层，另两项复用。`uint` 误传给幅度输入报 `E_TYPE`。把与掩码同宽的独立补码重解后传给优先编码能编译，但第一组即读错编号。
2. [图像描述子匹配与通道校准](../experiments/stage122/apps/README.md)分别覆盖 4,682 组和 993 拍。17 位的两份完整电路从显式串行扫描的 459/47、510/36 降至 325/26、385/16；状态不变。这个对照同时改变三个实现，不能把整个差额归给置位计数器。
3. [独立状态扫描](../experiments/stage122/hold/README.md)登记 `1ecd7061` 早于冻结，揭题与回放为 `c112d36d`。两版各通过 4,616 拍、四处故障和四格式综合前后检查。全局变化和分区变化同宽，接错时第 31 拍暴露。
4. [独立修改](../experiments/stage122/hold/README.md#配对修改本地校验远端分配建议)两份首稿各通过 3,223 拍，不需修订。两个独立会话均只改一份文件并读取相同的 3,452 字节公开材料；显式写法增 23 行、删 4 行，库版增 15 行、删 4 行。库版不再自行维护计数、低位优先和负数求幅度的规则，仍需保证三个输入各自来源正确。5 路分配器由 70/14 增至 72/15，不能保证短字节省逻辑。每臂一次作答，不据此推断生产率。

## 合并后的正式库复测

编译器修订 `70eb797f`，分别使用默认 release 和同源 LLVM ORC 程序。向三个入口传 `--standard stdlib`，从正式根选择导入，不把候选源码复制到调用方。组件及应用两份报告分别与冻结记录逐字节相同：12,149 组逐位检查、4,682 组匹配和 993 拍校准均核对解释及四种输出综合前后结果。上方 `probe` 在正式根编译，输入 `lanes=9, delta=128` 时五个输出都符合预期。

[变更检查](../experiments/stage122/edits/__main__.py)核对实际的 `std.coding` 和 `std.numeric` 特化名与来源。24 项常驻请求逐项对照干净构建，19 项成功请求共核对 928 组输入；其余五项按预期拒绝。库键从 `trial` 换为 `std`，缺根诊断仍是 `E_IMPORT`，第一行结束列从 20 变为 18。W=66 时三个实例都提示未覆盖，仍可执行。另用 ORC 核对 416 组，129 位按引擎上限报 `E_TARGET`。

从仓库根设置 `compiler` 与 `jit` 为两份可执行文件路径，按[依赖说明](../experiments/stage122/README.md)运行：

```sh
set -eu
out=$(mktemp -d)
python3 -m experiments.stage122 --compiler "$compiler" --standard stdlib >"$out/components.json"
python3 -m experiments.stage122.apps --compiler "$compiler" --standard stdlib >"$out/apps.json"
python3 -m experiments.stage122.edits --compiler "$compiler" --jit "$jit" --standard stdlib >"$out/edits.json"
cmp experiments/stage122/results.json "$out/components.json"
cmp experiments/stage122/apps/results.json "$out/apps.json"
```

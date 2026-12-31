# 公开工程：给分块归约器增加带通道编号的输入格式

## 基线与预登记

用 `5b30046c` 的 [BlockFold](../../../../examples/native/BlockFold.xum) 与[六组原始向量](../../../../examples/native/short.jsonl)为初始电路。原设计按低位起分成 N 项，项宽 W，模式 0、1、2 输出最小、最大、异或，模式 3 在最高位置故障，数据为零。输入无效时即使模式非法，输出与故障均为零；输入就绪透传输出就绪，组合电路本身不保存数据。先仅用打包宽度查询替代 Reply.data 中的 `W + 1`，保留公开参数、接口分组及顺序。把 Result 的两个字段调换，首个原始向量应该从 2 变为 4，说明总位宽相同不保证协议相同。

独立的第二个需求是从带通道号的采样块检出通道串位。保留紧排为 LAYOUT=1。LAYOUT=2 时每项低 W 位是数值，紧接其上是通道编号（能表示 N−1 的无符号位宽，至少一位），整项向上对齐至字节。填充位任意，任一编号与实际槽不符时输出同非法模式。新增检查只归工程，不进入编译器。先用 F66 已有写法，再把相同硬件改为签名内私有尺寸、局部数值和布尔函数、静态选择与布局查询。两版都只能覆盖 N、W、LAYOUT；不改变原工程的合同。

[独立期望](oracle.py)从解包后的各输入值及损坏的标签位置计算，在打包前确定结果。穷举两组小位宽数据，另查非整字、非二次幂、16 路和总输入跨 128 位的情形。对各版分别核对解释、双 RTL 与两种 RTLIL 通用综合前后、首个差异和复原、面积和状态，错误必须能被判据检出。拒绝非法尺寸、布局、覆盖派生量及编译期读取信号。未用吞吐与时序指标推断物理效果。

## 看通道号如何参与判错

从仓库根执行。先构建默认开发版 `xumi`。旧版基线可用 `plain` 版本，`typed` 版本需要支持[编译期函数和布局查询](../../../../docs/compile-time.md)。

```sh
d=experiments/compile_time/domains/fold
target/release/xumi "$d/typed/BlockFold.xum" --sim examples/native/short.jsonl
target/release/xumi "$d/typed/BlockFold.xum" -P LAYOUT=2 --sim "$d/tagged.jsonl"
```

按默认 N=3、W=4，带编号时每个字节的最低 4 位是值，中间 2 位是编号，最高 2 位忽略。[七组向量](tagged.jsonl)中的 `0xecd7c2` 自低到高携带 2、7、12，编号为 0、1、2。第一次下游停顿时，最小值 2 已可见，但尚未交付；下一次才交付。把最高字节从 `ec` 改成 `fc` 只改变编号，模式仍合法，应该给出 16 而非最小值 2。取消输入后则输出无效且数据为零。

## 复测

按照[编译期运算对照中的构建方法](../../../../docs/constant-math-domains.md#从仓库根复测)分别从 `5b30046c` 和新实现修订构建程序，令 `old` 和 `new` 指向这两个程序。需 Python 3.10+、Icarus（含 vvp）及 Yosys。在同一个工作目录内先后放置不同版本，核对原始输出、通用综合成本、刻意错接、诊断和恢复结果。

```sh
python3 -m experiments.compile_time.domains.fold "$old" "$new" > target/fold.json
diff -u experiments/compile_time/domains/fold/results.json target/fold.json
```

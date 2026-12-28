# 90d　定位连续修改时的私有页增长

沿用 [90c](../stage90resident/README.md) 的三文件打开顺序、三步修改、完整诊断、未保存文本和两次独立的 9 拍解释执行。仅重放 `persistent` 连续工作段，不计时，不混入停顿唤醒和进程死亡。固定静态 RC2、逻辑 CPU 4 或 5，保留原测量和判据。每 101 轮核对一次。生产进程内不设置 GC 阈值，不强制回收。

- `plain` 在无探针的开发版服务执行 4,040 轮，共 12,120 次修改。分别读取 Python 与 Rust 进程的私有页、RSS 和 PSS。区分启动阶段、404 轮原边界和十倍长序列。
- `objects` 在隔离副本的服务进程中插入只读计数，比较当前及已替换文档、单轮工作区、工程对象、依赖遍历闭包与自然 GC 次数。用弱引用核对旧文档和工作区是否被持续持有。插桩会影响 GC，进程的驻留数据不能代替原版。
- `trace` 单独记录 Python 分配来源，缩短至 808 轮。按多个采样点检查存活分配来源，区分可见分配与整个进程的私有页。只在实验中对照去掉递归闭包后的依赖遍历，检查改动能否独立解释增长。

持续持有的判定需要对象或分配来源随轮次一起增长。私有页不下降不足以确认泄漏。短样本回落不能证明无限期稳定。原文件、锁、每次诊断和首次执行必须一致。

## 采集与复算

`objects` 和 `flat` 使用相同的对象计数。后者仅在独立服务进程里把 `Project.units` 换成模块级递归函数，后序访问及去重规则不变。每点记录替换文档、工作区弱引用集合大小、GC 跟踪的三个类及局部遍历函数数量。每次发完通知后采样。外部客户端读取私有页与内部探针记录属于同一轮，读数可能前后相差一次对象枚举。不要把 `trace` 进程工作集与其余三组直接比较。

在仓库根用 Python 3.11+ 复算[原始记录](rc2/)，另做负例测试。重采集使用 Linux、Python 3.14.4、taskset、procfs、inotify 和可执行的临时目录。重放历史实现用冻结修订 `60998739`，程序是相同 RC2 静态版。新输出指定未使用的目录。单项加 `--quick` 仅跑 101 轮，复算程序会拒绝短测。

```sh
python3 -m experiments.stage90memory.review
python3 -m unittest discover -s experiments/stage90memory -t .

compiler=target/p83build/one/dist/kit/xdl
out=target/new90d
for mode in plain trace objects flat; do
    case $mode in
        plain|objects) cpu=4 ;;
        *) cpu=5 ;;
    esac
    taskset -c "$cpu" python3 -m experiments.stage90memory.run "$mode" --compiler "$compiler" --out "$out"
done
python3 -m experiments.stage90memory.review "$out"
```

`samples` 为按 PID 分列的私有干净页与脏页之和、RSS、PSS 和 Swap（KiB）。`log` 记录弱引用、对象数、GC 次数或 `tracemalloc` 的当前与峰值字节及前 12 个存活分配位置。每个位置依次为文件尾部路径、行号、块数和字节。位置未入前 12 项时复算的字节数记 `null`。冷执行摘要为顺序串接每次实际轨迹十六进制摘要后再取 SHA-256。诊断摘要沿用 90c 的规范化规则。记录的输入代码摘要可用于识别采集版本。重采集若改动项目遍历次数或源码位置，应另外制定采样条件。

[候选补丁](project-units.patch)可在历史修订上运行 `git apply --check experiments/stage90memory/project-units.patch` 校验。这里的 `flat` 在服务进程中用 Python 临时替换实现，未套用工作树补丁。验证开发版实际改动时用新的输出目录运行 `plain` 与 `objects`，另复测项目与编辑器回归和 90c 两窗。勿用归档 `flat` 代替新源码验证。

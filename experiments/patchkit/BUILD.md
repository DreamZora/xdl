# 1.0.1 工程包复测

[随包上手](START.md)与[迁移检查](CHANGES.md)可以在解包目录直接使用。本文供维护者从完整 Git 历史重建。这里只验证工程包，配套材料和性能另行复核。

## 从仓库根构建

需要受信的 Linux x86-64 环境、Python 3.14、Rust 1.99.0、离线 Cargo 缓存、readelf、静态链接环境和支持无特权命名空间的 bubblewrap。选择已核验的修订和全新工作目录。构建器不会读取 `target/release` 中已有的编译器。

```sh
set -eu
rev=$(git rev-parse 'legacy_v1.0.1^{commit}')
work=$(mktemp -d)
python3 -m unittest discover -s experiments/patchkit -t .
python3 -m experiments.patchkit --revision "$rev" --out "$work/one"
python3 -m experiments.patchkit --revision "$rev" --out "$work/two"
for file in xdl-1.0.1-linux-x86_64.tar.gz kit/xdl isolation.json report.json SHA256SUMS
do
    cmp "$work/one/$file" "$work/two/$file"
done
```

源码、依赖锁、示例、标准库和文档按同一修订的 Git 归档读取。静态程序不应含动态解释器或运行时动态依赖。清单只准 37 个文件，标准库恰为两份声明和三个模块。显式文件名和内容双重检查会拒绝多余源文件、私自换掉的示例和旧版内层清单。Linux 目标的 37 项 Cargo 依赖与原 RC2 目录逐字节相同，另核对源码锁内的来源与摘要。其他平台独有的包不计入目标依赖。

## 独立核对下载包

在运行下载内容前，从受信渠道取得完整源码修订 `rev` 和外部 SHA-256 `expected`，将 `download` 设为工程包路径。在包含验收脚本的仓库根执行。下列命令只读文件和提交，不执行下载的程序。

```sh
python3 -m experiments.patchkit --verify "$download" --sha256 "$expected" --revision "$rev"
```

## 隔离验证

每次构建在两个独立副本分别运行 92 条命令，各含 33 次预期拒绝。程序仅可读各自安装副本，环境变量清空，不能访问主机目录或网络。分别在 `/kit` 和含中文、空格的绝对路径中执行。扩展绑定报告里的绝对路径会随安装位置变化。逐一核对其实际路径与文件摘要，比较两次输出时仅归一化该前缀。其余输出按原始字节比较。一次构建的两份结果须相同，保留一份命令、退出状态及输出摘要到 `isolation.json`。

- Blink 和 V1 对照逐行结果，另验分频参数错误、修复和未编入 ORC 时的明确拒绝。多时钟样例验证两域的同步复位预算。
- 原生类型、分频器与正式库例子检查四种输出。LimitStage 的来源图只允许本身和五个标准库文件，覆盖 10 拍饱和、反压、同沿替换、同步复位。
- XStored 在 16 种宽度分别跑 8 拍，另核对两个位宽组件四个参数点的全部 74,496 个二态输入。检查三个默认签名、非法参数、两个旧默认位宽的调用错误、移出的库和导出名。
- 用户库验根目录顺序、缺失导入、编辑后首错和恢复。扩展验引脚、双 RTL、锁失效及恢复。绑定报告的物理验证状态必须为 `not_run`，器件实测由独立流程负责。

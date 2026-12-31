# 81　从未保存的库修改到正式构建

**F51 已修正单工程编辑器漏读 `library_roots` 的问题。** 在 [7a49733c 的反例](../experiments/stage81editor/test_workspace.py)中，Rust CLI 给两个目录能生成 SystemVerilog，编辑器用同一工程清单打开顶层却报 `E_IMPORT`，停在首行的 `demo.panels`。即使给传递库精确绑定仍无法加载第一层。原因是编辑器只跟踪精确映射，向编译器发检查请求时也漏掉了目录。修正在 `933a30ef`，交叉检查和[逐步记录](../experiments/stage81editor/results.json)在 `b1e74477`。

## 一个新工程

[临时工程](../experiments/stage81editor/__init__.py)有三个模块和两个库索引。顶层通过 `demo.panels` 实例化中间级，后者通过 `demo.ops` 实例化三位混合器。两个目录名都含空格和中文。清单写 `library_roots = ["甲 目录", "乙 目录"]`，路径相对清单。编辑服务用 `python3 -m xumi_tools.editor lsp --compiler "$xumi" --project "$manifest"`，清单变更后重启。客户端以标准输入输出交换 LSP 消息。

[编辑器](../xumi_tools/editor/diagnostics.py)随每次编辑重新跟踪已存在的候选和仅在内存中的索引。精确映射优先，原目录按请求传给 Rust 选取和判错。没有增加自动搜索目录、编辑器参数或新的语言规则。

| 实际操作 | 观察 |
| --- | --- |
| 不保存叶模块，将 `d ^ m` 改为 `d ^ missing` | `E_NAME` 定位 `Top.stage.unit`。叶文件第 2 行 UTF-16 区间 [18,25)，关联中间文件第 3 行 [9,13) 的实例名。区间从零计列。按范围修复后版本 2 清空诊断 |
| 仅在内存中新建乙目录的同名索引，内容与甲相同 | `E_LIBRARY` 指向未打开的中间文件第 1 行 [7,15)。关闭乙索引后清空，磁盘没有新文件 |
| 将 `demo.ops` 精确绑定为甲索引，乙目录放坏索引 | 检查通过，从中间级的 `O.Mix` 跳到甲目录的叶声明第 1 行 [7,10) |
| 建锁后只在内存中将异或改成按位与 | 编辑检查允许有效源码。请求预备重命名顶层别名时收到 `-32602`，原因 `E_LOCK`。撤销叶修改后可预览顶层两处替换。原文件和锁未改写 |

## 常驻结果如何核实

[复测脚本](../experiments/stage81editor/__main__.py)对每份程序各发 11 次 V1 请求，共用同一进程。另在 11 个空目录分别将对应修改真正写入磁盘，以新 V1 进程和 CLI 核对。7 次有效请求各穷举两个三位输入的 64 个组合，每份程序共 448 组。Python 整数运算给出独立预期，解释轨迹逐项比对。双 RTL 和来源图分别与新进程对照，叶赋值均落在两种 RTL 的第 6 行，注释指向 Xumi 第 2 行第 17 列。

- 相同请求和未知名修复后都复用原计划，重建 0 份。异或改按位与、切到仅在内存提供四个库文件的乙根、切回磁盘内容时各重建 3 份，切回后三项产物摘要全部恢复。
- 未知名、两种根顺序的重名冲突及不给根分别得到 `E_NAME`、两次 `E_LIBRARY` 和 `E_IMPORT`。比较诊断的文件、行、起止列，未知名还核对调用实例。邻近目录故意放置损坏的同名索引，未被自动加载。
- 另用工程构建命令写锁。热缓存和无缓存分别复跑 5 步。初次复用、撤销修改、移除冲突时两种构建的单元报告除缓存状态外相同。保存叶改动后旧锁报 `E_LOCK`，定位到叶的 `sha256`。新增冲突索引先报 `E_LIBRARY`。两组失败诊断分别完全相同，所有步骤均保留原锁字节。

**范围。** 目录接入限定为单工程清单，可有多文件和传递源码库。[多包独立作用域](logical-project.md)仍用工程构建工具核验。LSP 未接入各依赖包独立的目录根，不能合并为全局路径，已有多包精确映射保留。未测外部文件监听、符号链接别名、物理绑定和 RTL 外部仿真。编辑器逐次调用独立的编译器检查，长会话的复用次数只归 V1。两种 RTL 在本例文本相同，不据此推断一般方言等价。

## 从仓库根复测

用 Python 3.12 以上及 Rust 版 Xumi，无需 EDA 工具。实测 Python 3.14.4。开发版 `f80900b2` 与静态版 `b7e186a6` 各通过三项真实编辑服务检查、常驻对照和锁检查。开发版另通过下列四组既有回归共 65 项。其它程序重测可只给一次 `--compiler`，输出新报告。核对原始两份程序和完整归档才加 `--check`。

```sh
python3 -m experiments.stage81editor --compiler target/release/xumi
python3 -m experiments.stage81editor --compiler target/release/xumi \
  --compiler target/p78pr/fixed/xumi --check
export XUMI_EDITOR_COMPILER=target/release/xumi
for group in editor stage31editor stage52editor stage47e; do
    python3 -m unittest discover -s "experiments/$group" -t . || exit 1
done
```

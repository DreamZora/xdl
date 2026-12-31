# 47e　跨文件定义、引用与重命名预览

[45c 第八项](stage-45c.md#有限验收范围)的首批可编辑符号为**已展开的非顶层模块**和**显式逻辑导入简称**。例如在 [PipeAdd](../experiments/logical_project/workspace/PipeAdd.xum) 的 `Pack.Join` 上，选择 `Pack` 指向本文件的 `as Pack`。选择 `Join` 指向[实际模块](../experiments/logical_project/workspace/lib/Join.xum)的声明。该工程上锁，允许预览 `Pack` 改为 `JoinLib`，修改 `Join` 则会影响锁中的库源，整组拒绝。

## 使用

用支持标准流 LSP 的编辑器打开可信工程。Python 3.11+，Rust 编译器需支持 V1 的 `sources` 和 `ir`。从仓库根启动。

```sh
cargo build --release --locked --bin xumi
python3 -m xumi_tools editor lsp --compiler target/release/xumi \
  --project experiments/logical_project/workspace/xumi.toml
```

1. 在模块声明、库索引的 `export` 或 `private` 成员名、实例类型或导入简称上查询定义或引用。位置须在标识符内部。引用列表包含各个实例类型和相应索引项。按客户端的 `includeDeclaration` 决定是否另含实际定义。未覆盖的位置返回空结果。
2. 重命名前打开所有需要改动的文档。对库成员通常包括定义文件、索引和调用者。编辑器须支持 `textDocument.rename.prepareSupport` 及 `workspace.workspaceEdit.documentChanges`。多文件还要求 `failureHandling` 为 `transactional` 或 `textOnlyTransactional`。
3. 客户端先请求 `textDocument/prepareRename`，取得可编辑区间与原名。随后在同一处请求 `textDocument/rename`。服务器返回带每份文档版本的 `WorkspaceEdit.documentChanges` 供客户端核对和应用。每条修改只替换一个标识符。准备结果一次有效。打开、关闭或修改文档后重新准备，包括关闭后用原版本号重开。过期请求返回 `-32801`。若客户端附加了 `textDocument.version`，同时校验此字段。
4. 无清单时，沿用[显式库映射](logical-editor.md)与打开的调用者。单独打开索引不足以验证实例，应打开使用它的顶层。工程锁检查需要指定 `--project`。服务不扫描目录、下载包或尝试更新锁。

## 如何保证归属和整组拒绝

[导航](../xumi_tools/editor/navigation.py)复用[诊断工作区](../xumi_tools/editor/diagnostics.py)，取当前文档和与其共享输入的调用组。向 Rust 一次请求同一组的来源和硬件图。检查源文件集合与内容摘要，按实际实例边找到被调用模块的声明。按成员文件、逻辑键、库名、可见性核对索引。导入简称按文件内绑定区分。注释、引号内路径和同名信号不会成为模块引用。坐标按 UTF-16 返回。

[重命名](../xumi_tools/editor/rename.py)记录准备时的文档版本、磁盘输入、清单和锁。拒绝遮蔽已有声明、未打开的待改文件、变更中的磁盘输入及可能在未展开模块内出现的引用。存在工程依赖或已有锁时，调用原工程解析和验锁入口。锁定的包或库源、这些来源的未保存更改、与锁不一致的加载集合均阻止预览。未上锁工程可以一起修改导出名、定义和调用处。

所有候选先在内存编译。检查修改前后的文件归属、逻辑键绑定、每个特化的实例边、连接和所有符号的定义位置。位置只可按此前的替换长度平移。随后重查工程锁和磁盘快照。任一步失败不返回部分编辑。全部替换标识符合计超过 16 MiB 也拒绝。服务器不写文件，不发送应用修改请求。实际应用和保存由客户端负责，返回后外部写入与文件系统事务超出服务控制。

**范围限制。** 引用只覆盖当前已检查的实例和调用组。未打开的外部工程、未展开的模块体和其他配置没有完整索引。潜在漏改时采取保守拒绝。暂不重命名顶层、端口、信号、实例、隐式简称、路径导入名、逻辑键、文件名和生成模板。改名可能改变后端标识符或外部约束，服务未检查外部脚本。同步调用编译器，未测大工程时延和实际编辑器插件。

## 复测

[事前判据](../experiments/stage47e/README.md)见 `5622269`。原入口四项请求均返回 `-32601`。导航在 `7ffbebc`，重命名在 `514412a`，[跨调用方及整机重放](../experiments/stage47e/test_rename.py)在 `6dd3a68`。

```sh
export XUMI_EDITOR_COMPILER=target/release/xumi
python3 -m unittest discover -s experiments/stage47e -t .
python3 -m unittest discover -s experiments/editor -t .
python3 -m unittest discover -s experiments/stage31editor -t .
python3 -m unittest discover -s experiments/stage45fmt -t .
```

- [导航测试](../experiments/stage47e/test_navigation.py)用相同库名和导出名的两份绑定、跨行简称、内存中移动的声明和整体搬移后的多包工程复核定义区间。同一模块由两个包以不同简称引用，私有帮助模块仍指向本库声明。
- 真实标准流会话覆盖先换简称再改导出、同名信号、两个共享库的调用方、同一行两次私有调用、CRLF、制表符和含非 BMP 字符的注释。核对重名、保留字、错位、过期、重开、缺少事务能力、锁和磁盘变化。另用小限额检查重复替换的总字节。
- [PipeAdd](../experiments/logical_project/workspace) 的顶层、锁和[事件](../examples/stage10/events.jsonl) SHA-256 前缀依次为 `bfb663e1`、`ab0892f7` 和 `2440fe97`。改根文件简称后，选区排版第二次为空修改。故意制造两个未知名称，先报 `absentA`，修复后再报 `absentB`。修复两处后在空目录使用原锁重建，6 个时钟事件与原预期一致。沿用[45b 对照](stage-45fmt.md)，去除位置列号的 IR 和时序结果一致，关闭来源注释的四种输出字节相同。这里验证简称变化，未对模块改名承诺输出字节不变，也未重新综合。

新增 13 项分别在 SHA-256 前缀为 `d7c506d0` 和 `bee3e368` 的两个编译器上通过。前者另通过原有编辑器 31 项、镜像 10 项和格式化 13 项。

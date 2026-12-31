# 阶段 31 · 编辑工程中的存储镜像

沿用[逻辑导入和包级检查](logical-editor.md)。基线为 `0c6e7f3`。Rust [V1 加载器](../src/session/v1.rs)的 `overlays` 只覆盖 Xumi 源文件和导入，镜像由 `images` 绑定并按数据文件读取。本项只改编辑器，复用 Rust 的字宽、深度和 [E_IMAGE 诊断](../src/elab/memory.rs)。

## 预登记

- [双包工程](../experiments/stage31editor/fixture/xumi.toml)用同一地址读取两组 ROM。Pair 绑定 CODE，8 位，依赖包 Table 绑定 DATA，4 位。各三字。初值分别为十六进制 `01 02 03` 和 `a 3 f`。子包数据文件名有空格，后缀为 `.mem`。不限定 `.hex`。
- 打开顶层后仅改未保存的子模块源码，把 `init DATA` 改为缺失名称、父级独有的 CODE，均应拒绝并定位实际声明。父级可使用依赖已声明的 DATA。切回后诊断清空，磁盘不变。
- 将 DATA 第三个字改为 `10`，应在镜像第 3 行报告越宽，保留实例 `Pair.table` 和子文件第 3 行的 `DATA` 关联位置。另测不合法字符、缺少末字且无末尾换行、额外的字、修复、关闭恢复和磁盘文件消失。未声明文件不得作为镜像打开，排版不得改写数据。
- 单独核对 V1 对镜像路径和内存覆盖的处理。用真实标准流子进程验证编辑往返，检查临时副本清理，原编辑器回归另计。

## 使用

在可信工作区从仓库根运行。编辑器需 Python 3.11+ 和支持 V1 的 Xumi 编译器。

```sh
python3 -m xumi_tools.editor lsp --compiler target/release/xumi \
  --project experiments/stage31editor/fixture/xumi.toml
```

将这个命令设为客户端的标准流语言服务器。让客户端把本工程声明的镜像文档也发给它。打开 [Pair](../experiments/stage31editor/fixture/Pair.xum) 和 [DATA](../experiments/stage31editor/fixture/table/data%20words.mem)，把末行的 `f` 改成 `10` 即可观察错误，改回即可清空。无需保存文件。镜像由清单中的路径识别，即使扩展名为 `.xum`，服务也只提供数据诊断，格式化和符号列表返回空数组。

## 编辑与检查

- [工程读取器](../xumi_tools/project/manifest.py)解析各包声明的相对路径。[工作区](../xumi_tools/editor/diagnostics.py)向 V1 传入顶层可见的名称和路径。先检查实际层次，保留调用者实例和 `init` 位置。通过后分别检查镜像集合更小的包，只传入该包及其依赖的镜像，防止借用上级和兄弟包的名称。
- 源码以原路径和 `overlays` 提交。已打开的镜像按当前内容写入每次检查独有的临时目录，完成或异常退出检查时清理。诊断映射回原文件 URI，按 UTF-16 计算范围。未打开的镜像从工程路径直接读取，关闭文档会恢复磁盘内容。每次复制前复核文件身份，避免启动后新建的硬链接被副本掩盖。
- 沿用同步检查和每个顶层首错的限制。编辑通知触发重查，不监视外部文件变化。修改清单或新增绑定需重启服务。此入口只进行编译检查，不自动调用项目脚本、仿真或锁文件更新。

## 验证

```sh
export XUMI_EDITOR_COMPILER=target/release/xumi
python3 -m unittest discover -s experiments/stage31editor -t . -v
python3 -m unittest discover -s experiments/editor -t .
```

Python 3.14.4，编译器 SHA-256 为 `5315edc05682046c7e0fa53432965024610356db9756113dd5bdf9e88c9e3bdb`。[新增测试](../experiments/stage31editor/test_images.py) 10 项、原编辑器回归 31 项均通过。

- V1 直接接收两条请求。把镜像路径覆盖为非法数据，检查仍通过。改为覆盖源码并引用未绑定的镜像，得到源文件上的 `E_IMAGE`。
- 9 项标准流测试检查预登记条件、兄弟包隔离、CRLF 和非 BMP 字符、文件角色优先于扩展名，以及编译器启动失败后的清理。补测中曾出现两条路径在编辑时变成同文件硬链接却通过检查，加入复制前检查后得到 `E_IMAGE`，恢复独立文件后错误清空。
- 其中一项用 [R8 三包生成器](../experiments/stage26cpu/workspace.py)构造 `handoff`，由 machine 绑定 CODE 和 DATA。将逻辑导入的 BootRom 源码在缓冲区下移一行，并把固件首字改为 `100000000`。诊断定位到原镜像的首字和实例 `R8Top.machine.boot`，关联到移动后的 BootRom 第 20 行。修复后清空，磁盘固件未变。该项只检验编辑过程。

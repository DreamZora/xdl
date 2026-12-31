# 45b　格式化写回和编辑器选区

[原有编辑命令](stage-14-editor.md)保留标准输入、标准输出及 `--check`。本轮新增显式单文件写回与 LSP 选区排版。仍由 Rust 检查源程序，未引入语言规则。

## 从仓库根使用

```sh
python3 -m xumi_tools editor fmt examples/blink/next.xum
python3 -m xumi_tools editor fmt --check examples/blink/next.xum
cargo build --locked --release --bin xumi
mkdir -p target
work=$(mktemp -d target/format.XXXXXXXX)
printf 'module X(in x:bit,out y:bit){\ndrive y=x\n}\n' > "$work/X.xum"
python3 -m xumi_tools editor fmt --write "$work/X.xum"
cp -R experiments/logical_project/workspace "$work/app"
python3 -m xumi_tools editor fmt --write "$work/app/io.xumt" --project "$work/app/xumi.toml" --compiler target/release/xumi
python3 -m xumi_tools editor lsp --compiler target/release/xumi --project "$work/app/xumi.toml"
```

- 预览和 `--check` 只做排版检查。输入文件省略时使用标准输入。`--check` 一致返回 0，需调整返回 1。出错返回 2。普通成功预览输出源码，检查与写回均不输出源码。
- `--write` 只处理一个具名的 `.xum` 或 `.xumt`。默认编译器位于工具所在仓库的 `target/release/xumi`，也可指定可信的 `--compiler`。在工程里传入 `--project xumi.toml`，写入时序文件必须给出该清单。逻辑库可另用可重复的 `--library common.math=path/to/math.xum` 绑定。只对可信工作区执行，该检查会读取声明的依赖。
- [写回工具](../xumi_tools/editor/write.py)复用编辑器内存快照。先检查原内容，再检查确有变化的候选。重复排版须逐字节一致。保留换行、注释、引号内路径和逐行记号。时序预算的正负号和数值排在一起，例如 `min -0.05ns`。普通减法仍在运算符两侧加空格。
- 清单里有模块文件并不能证明它的正文已经受检。在[逻辑包](../experiments/logical_project/workspace/lib/Spare.xum)里把未使用的私有模块改为引用不存在的信号，原有顶层检查仍可通过。写回还要求实际硬件 IR 包含该模块的源文件，否则报 `module body not checked by this top`。这时可用能实例化它的工程或将其作为单模块检查。库索引按其声明检查，未被调用到的所有特化仍需另外验证。
- 仅替换确定有变化的文件，拒绝把工程镜像当作源码、拒绝链接和非普通文件。新内容落到同目录临时文件，保留原读写执行位，替换前重查文件身份、元数据和内容。验证或替换失败时清理临时文件。此操作会更换 inode，不承诺复制扩展属性、所有者或 ACL。没有锁住其他写入者，最终检查到原子重命名之间仍有竞争窗口。
- 排版不自动修改清单、镜像或锁。依赖源文件的字节发生变化后，原锁仍应报 `E_LOCK`。需按[工程命令](stage-14.md#独立单元与交付)复核变动后显式用 `--write-lock` 更新锁。

## 编辑器

[语言服务器](../xumi_tools/editor/server.py)保留全文 `textDocument/formatting`，新增 `textDocument/rangeFormatting` 并声明 `documentRangeFormattingProvider`。按 UTF-16 位置把非空选区扩展到触及的完整行，右端在下一行的首列时不包括该行。使用全文确定括号和缩进层次，只返回所选行的替换文本。空选区、已经符合要求的选区和工程镜像均返回空修改。选区跨越未完成的语法时仍需保证整篇的引号和括号完整。

编辑请求保留 `tabSize` 1～16 和 `insertSpaces`。越界、反向、代理对中点及非法选项返回请求错误。编辑器的排版结果限制为 16,777,216 个 Unicode 字符，防止深层缩进放大文本。服务器不写磁盘。真实标准流测了非 BMP 字符、CRLF、半开区间、制表符、增量应用、关闭后请求与错误恢复。未实测特定编辑器插件。

## 等价与反例

[事前判据](../experiments/stage45fmt/README.md)见 `b1b0875`，写回入口 `67e065d`，选区排版 `5968dfa`，工程对照 `eed19fb`。基线编译器 SHA-256 前缀 `d7c506d0`。两次独立重建的[归档](../experiments/stage45fmt/results.json)逐字节相同。每个工程均在私有副本中给指定文件的每个非空行多加两个空格，再逐个写回。两端均以独立进程冷建，未指定的文件内容保持原样。

| 工程 | 实际写回 | 前后各自检查 |
| --- | ---: | --- |
| [逻辑库 PipeAdd](../experiments/logical_project/workspace) | 6 份，含私有成员、逻辑库索引和约束 | 6 个时钟事件。依赖变更后旧锁报 `E_LOCK`，锁文件未变 |
| [带 I/O 预算的 RAM](../experiments/stage15) | 2 份 | 12 个时钟事件，含未知输出和读写冲突 |
| [分片重组与 CRC](../experiments/stage39hold/project) | 2 份 | 4,735 拍，含镜像、掩码写、取消和在途输出 |

保留行号、路径及所有语义字段，仅从源码位置删除列号后，三套工程的硬件图和时序结果均一致。关闭来源注释的 SV、Verilog、字级 RTLIL 和直接门级 RTLIL 各自前后字节相等。逐拍结果与各自已有预期一致。这里验证生成内容及解释器，未重新综合或布线。

13 项新增测试、31 项既有编辑器测试、10 项镜像编辑测试通过。[错误注入](../experiments/stage45fmt/test_write.py)覆盖候选未知引用、破损编码、链接、只读文件、重命名失败和检测到外部修改时保留新内容。[复测命令](../experiments/stage45fmt/README.md#从仓库根复测)可核对当前程序。

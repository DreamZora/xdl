# 第 136 阶段：在编辑器里检查未保存的电路

在[读数工程](../experiments/stage124/ports/xumi.toml)里给共享叶模块加一级寄存器，顶层的两路数据都晚一拍，组合标志 `busy` 不变。用同一个 `xumi` 进程可以在保存前看到两处变化、对应的源位置和新的状态位数。

## 启动与排版

在仓库根运行；安装版将 `target/release/xumi` 换为已安装的程序路径。只打开可信工程，导入的相对路径可以包含 `../`。

```sh
xumi=target/release/xumi
dir=experiments/stage124/ports
"$xumi" editor fmt "$dir/sample_stage.xum"
"$xumi" editor fmt --check "$dir/sample_stage.xum"
"$xumi" editor lsp --project "$dir/xumi.toml"
```

编辑器插件只需按 LSP 在标准输入输出收发带 `Content-Length` 的 JSON-RPC 消息。原来的 `python3 -m xumi_tools editor` 改用 `xumi editor`，去掉 `--compiler` 和 `--compiler-session`；服务直接保留各顶层上次成功编译的工程。独立模块无需清单。可以重复传入 `--library KEY=FILE` 补充根工程的显式绑定；清单内各依赖包仍各自解析本地库和库根。

- `fmt` 不给路径或给 `-` 时从标准输入读取，默认输出排版后的文本。预览和 `--check` 只检查排版。检查一致退出 0，需要调整退出 1，输入或操作失败退出 2。
- `xumi editor fmt --write source.xum --project xumi.toml` 检查原文和候选，确认排版幂等后只替换这个文件。模块正文必须实际展开；索引核对库声明，`.xumt` 必须属于清单。拒绝镜像、链接和会导致记号变化的写回。新文件在同目录写入，替换前重查原文与身份。若其他程序同时写入，最后检查与替换之间仍有竞争窗口。依赖文件变化后按工程流程复核并显式更新锁。
- LSP 的 `formatting` 与 `rangeFormatting` 返回编辑预览，不写文件。选区按半开区间扩展到触及的行，使用全文计算缩进，保留 LF、CRLF、注释和引号内路径。

## 从诊断跳到调用方

`didOpen` 和 `didChange` 的文本优先于磁盘，`didClose` 恢复磁盘输入。位置从 0 开始，列数按 UTF-16 单元计算。一个增量通知内的修改依次作用；若某一项切开代理对、长度错误或版本未递增，整次通知被拒绝。编译失败时查 `publishDiagnostics` 中的 `code`、`range`、`data.instance`、`data.params` 与 `relatedInformation`，可从叶模块的故障点回到顶层调用位置。

大纲使用 `textDocument/documentSymbol`。跳转和引用使用 `definition`、`references`；模块、数组、类型形参、常量表及实际展开的 `connect` 端点按声明和实例区分。例如 `relay[T=T]` 中左侧指向子模块的形参，右侧属于调用方。未选分支不能借用活动实例的端点。

改名先发 `prepareRename`，然后在同一位置发 `rename`。范围限非顶层模块、显式逻辑库别名和可确定归属的局部编译期声明。客户端须支持准备请求和带版本的 `documentChanges`；跨文件须打开所有涉及的文档并支持事务编辑。服务在内存中重新编译候选，核对调用、接线和引用归属后才返回预览。可能遗漏未展开的调用、覆盖另一声明或修改锁定依赖时拒绝预览。

## 固定基线，插拍，再撤销

只打开 `sample_stage.xum`，以版本 1 发送下列第一个请求的参数。编辑后把回复的 `baseline` 令牌和当前版本传给第二个请求。将示意 URI 换为实际绝对文件 URI。

```json
{"jsonrpc":"2.0","id":1,"method":"xumi/hardwareBaseline","params":{"textDocument":{"uri":"file:///work/sample_stage.xum","version":1}}}
{"jsonrpc":"2.0","id":2,"method":"xumi/hardwareDiff","params":{"textDocument":{"uri":"file:///work/sample_stage.xum","version":2},"baseline":"<baseline>"}}
```

| 未保存操作 | 实际回复 |
| --- | --- |
| 把 `sample` 再寄存到 `delayed`，以 `delayed` 驱动 `q` | `readout.a.delayed`、`readout.b.delayed` 各增加 7 位，声明状态从 14 增至 28 位。左右输出寄存器距离 1→2，`busy` 仍为 0，提示对齐风险 |
| 把 `din` 误写成 `ghost` | `readout.a` 上报 `E_NAME`，`status: invalid`，不返回旧差异 |
| 修复，再撤销插拍 | 修复后回到 28 位，撤销后 `diff.changed: false` |

成功回复的 `diff` 是[结构差异](stage-113.md)，在每侧位置附加 LSP `location`。旧侧指向固定时的文本。`edit` 中的 `rebuilt`、`reused`、`timingRebound` 对应该次编辑的实际检查，重复查询不会改写它。过期版本、替换或关闭的基线、磁盘依赖或候选库变化返回 `-32801`；清单变化后重启服务，重新固定基线。

[复测](../experiments/stage136editor/README.md)还按复位后的两次输入 47、29 核对叶模块输出：原版 47、29，插拍后 0、47。位数和距离来自展开图；器件资源和物理时序须另行测量。

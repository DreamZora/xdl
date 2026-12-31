# 第 162 阶段：按实例或共享声明预览修改

[面板](../experiments/stage162/panel.xum)的两个输入通道共用同一个采样模块。只给右路反相，应该修改右路的参数实参；给两个通道各加一个独立的清空信号，则要修改共享端口、两处调用和寄存器更新。用 `xumi editor edit` 在内存中完成整批修改、重新展开后查看硬件差异。源文件由编辑器持有，命令不写回。

## 从一处改参到两个调用方

从仓库根运行，先拿当前工程的 `snapshot`：

```sh
x="$PWD/target/release/xumi"
cd experiments/stage162
"$x" editor edit --project xumi.toml
```

将令牌原样填入以下请求的 `baseline`，保存为工程外的 `plan.json`，运行 `"$x" editor edit --project xumi.toml /path/to/plan.json`。计划也可以通过 `-` 从标准输入读取。

```json
{
  "baseline": "<snapshot>",
  "edits": [
    {"op":"parameter","instance":"panel.other","name":"MODE","value":"2"}
  ]
}
```

查看 `overlays`：只有 `panel.xum`，右路变为 `capture[MODE = 2]`。在 `diff.changes` 中，`panel.other.MODE` 从 1 变为 2，`panel.other.saved` 的输入改为反相。所有通道合计仍为 2 位寄存器。

另一方案从**同一原版**开始。复制[共享修改计划](../experiments/stage162/shared.json)，在顶层加入上述 `baseline`。预览新增 `clear` 输入，在两处调用分别连接 `clear_a`、`clear_b`，在 `next saved` 前引入 `let selected = clear ? 0 : active`。若两线交换，位宽仍正确，但独立的 `wiring.checks` 会以 `E_WIRING` 拒绝。

| 操作 | 修改位置与参数 |
| --- | --- |
| `parameter` | 指定 `instance` 完整层次路径、`name` 和 `value`。替换或增加一个具名值实参，不改变同特化的其他源码调用 |
| `default` | 指定 `module`、`name`、`value` 修改公共值参数的默认表达式。显式覆盖值不变，派生常量不可覆盖 |
| `bind` | 指定 `instance`、`name`、`value` 替换一个已有的具名数据输入表达式 |
| `add_input`、`replace_input` | 指定 `module`、`name`、`type` 和 `bindings`。前者在原端口后追加数据输入；后者替换原具名输入的类型。两者都要在 `bindings` 中为该模块的每个调用路径给出调用方表达式 |
| `next`、`drive` | 指定 `module`、`name` 和 `value`，替换唯一匹配的更新或输出表达式。可用 `"let":"新名字"` 先建立局部绑定再引用它；插入位置保留前面的依赖 |

`value`、`type` 和每个绑定值都是单行 Xumi 文本，不含行首尾空白、注释或第二条语句，例如 `"3"`、`"true"` 或 `"uint[W]"`。新名字不可使用保留字或捕获已有名字。数据输入的新增、替换及改接都需要在计划内提供独立的[接线合同](stage-126-wiring.md)，并覆盖变更的调用端点。没有预期来源时，不根据位宽猜测。

## 确认、撤回与并发修改

1. CLI 成功时读取 `xumi-edit-v1` 报告的 `baseline`、候选 `snapshot`、`notices`、`wiring` 和[结构差异](stage-113.md)。`overlays` 是绝对路径到完整草稿的映射，只含变化文件。可以直接将这份映射送入 V1 仿真或[常驻审阅](stage-159.md)；审阅使用自己的测试计划和基线令牌。编辑快照只标识源码工作区，不等于行为验证通过。
2. 不采用时直接丢弃预览。若客户端已整批采用，将原报告的 `undo` 对象作为计划再送给 `editor edit`，得到逆向预览。仅在当前内容和路径匹配原候选时有效。版本检查包含源码、清单、锁、绑定、时序、镜像和候选路径；`E_STALE` 时重新取快照。返回码 2 表示请求失败，不输出可应用的部分草稿。
3. 在 [LSP](stage-136-editor.md) 中先打开全部会修改的文件，调用 `xumi/hardwareBaseline`。然后发 `xumi/hardwareEdit`，参数为 `textDocument`（含当前版本）、`baseline`（刚固定的 LSP 令牌）、`plan`（上述操作和合同，无需 CLI 基线）。结果的 `documentChanges` 含每个文件的原版本和替换文本；多文件必须支持事务编辑。任何参与的缓冲区版本发生变化，旧请求返回 `-32801`。撤回时重新固定当前工程，`plan` 使用上次返回的完整 `undo`。
4. 只修改根工程的顶层与本地模块。不能改写锁定依赖、导入库或目标包。未展开分支里可能有同名调用时拒绝更改共享声明；多个层次路径共享一个源码调用时不能只改其中一条。改参数若使同批其他操作转移到别的分支，也会拒绝。仅检查当前工程根的实际配置；别的参数组合另做[矩阵验收](stage-153.md)。

## 实测

- `4651432c` 固定独立预期，原版两项新需求均在第二拍失配。`1511fb00` 的[隔离复验](../experiments/stage162/README.md#在只读工程中复验)在普通构建和启用 LLVM ORC 的构建上分别使用解释器及 ORC。两份预览各通过四拍，寄存器数量和一拍延迟不变，常驻覆盖层与冷构建的四种输出相同。撤回恢复原字节、原输出与原轨迹。
- [交错声明与类型化配置](../experiments/stage162/typed/update.json)在同一批操作中将 0、false 改为 3、true，并在静态分支之后插入局部信号。四种输入组合都符合预期；`flagged` 的逻辑深度从 0 变为 2，延迟仍为 0。超出标注覆盖只报 `N_UNVERIFIED_PARAMS`；0 与 false 互换则报 `E_PARAM`。
- [结构编辑回归](../tests/editor_edit.rs)另查在两处调用间将输入从 bit 换成三位、同宽误接、重复绑定、注释与 CRLF、未保存缓冲区的版本与逆向恢复。用 `cargo test --locked --test editor_edit --test editor_navigation --test editor_session --test editor_format` 复查。

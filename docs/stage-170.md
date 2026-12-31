# 第 170 阶段：拿到 RTL 就能复验固定配置

`xumi export` 一次编译，交付 RTL、接口、源码映射、可选的端口检查器和调用方准备的独立测试台。下游只需要自己的 RTL 工具。比如要验证字节穿过两级反序器后是否原样到达：

```sh
d=experiments/stage170
out=$(mktemp -d)
target/release/xumi export "$d/relay.xum" --lib "$d/reverse_byte.xum" \
    --out "$out/relay" --format v --require round_trip --example "$d/relay_tb.v"
cd "$out/relay"
sha256sum -c SHA256SUMS
iverilog -g2005 -tnull design.v
iverilog -g2005 -s tb -o ../sim -DXUMI_CHECK design.v checks.v example.v
vvp ../sim
```

应看到 `PASS 260`；`CHECK` 的三位分别是触发、判定和违反。若某次上升沿前为 `111`，本次已判定且失败。只测两拍时，两拍历史还没有填满，`000` 不算验证成功。更换 `--format sv` 时，独立解析 `design.sv` 并使用 `-g2012`。两种格式可接[同一个测试台](../experiments/stage170/relay_tb.v)。

## 生产端怎样交付

- 和直接编译一样，用 `-P NAME=VALUE` 选具体参数，`--lib`、`--library`、`--library-root` 和 `--image` 显式传入依赖。交付物不需要 Xumi 工程目录。原文件路径保留在调试信息中，交付前应检查是否适合共享。
- `--out` 指向**尚不存在**的目录。全部文件准备好后一次发布。命令行返回与 `manifest.json` 相同的 JSON。固定配置的 `signature` 含实际参数、域、时钟、复位、各引脚方向、位宽与具名布局。`definitions` 是按依赖排序的定义，`compile_order` 只列综合设计文件；本版把全部定义按顺序放在同一份设计文件中。
- `map.json` 与同次 `--emit map` 的格式一致。具体实例与子模块实参在相应定义下。接收方可用随包 `SHA256SUMS` 拦截错配或修改的文件；该表不能替代对交付来源的信任。发送方可在相同命令后追加 `--check`，从原输入重建并核对整个目录；少件、多件、改动或链接均报 `E_STALE`，不修改旧目录。仿真输出请放在包外。
- `--example` 原样复制一份独立的 Verilog 或 SV 测试台，分别命名为 `example.v`、`example.sv`，不执行也不自动收集依赖。由提供方按硬件要求给出预期，不从待测 RTL 反推。测试台未提供时清单中 `example` 为 `null`。

## 从设计内断言到接收方监测

[字节中继](../experiments/stage170/relay.xum)把断言写在实际接入子模块的层次：

```xumi
verify rising(clk) before reset high(rst) {
    assert round_trip: echo == past(code, 2)
}
```

- 每条合格断言导出为 `checks.v` 中的一个 `XumiCheck_规则名` 模块。模块的同名输入接实际 DUT 的全部输入和输出，不会再实例化一份 DUT。三根输出沿用[属性检查器](stage-134-properties.md)的 `xumi_hit`、`xumi_checked`、`xumi_failed`，均在上升沿前读取。测试台定义 `XUMI_CHECK` 才例化观察器；其他接收方可自行选择例化方式。综合不用读取这两份文件。
- 支持顶层单上升沿域、同步高或低有效复位、`before`、二态引脚的同拍断言，可带 `when`、`enable`、`cancel`、`past`、`stable`、有符号比较和位逻辑。需先给一个有效复位沿。取消或复位清除历史，禁用时冻结，历史不足按[原生监测](stage-127.md)处理。例如 `0 & past(data_bit, 2)` 即使前两拍也能判为 0。激励或观测引脚含未知位时，请用原生事件检查，勿把未知当成未触发。
- `verification.rules` 按特化和规则列出源码、相位、模块名或不可导出的原因。子模块内部规则、非端口值、沿后规则、有未决窗口的期限、`assume`、`cover`、`require(...)` 等保留给原生检查。保留了 `xumi_live` 和三根结果引脚的名称，检查器名称也不能与设计定义冲突。相同验证块中的其他断言仍按各自使用的信号独立判断。
- 交付时重复写 `--require NAME` 指定必需的顶层断言；不存在、仅在子模块中存在或超出支持范围报 `E_EXPORT_RULE`，不发布。省略此选项依然列出所有规则。`verification.status` 的 `none`、`unsupported`、`partial`、`exported` 分别表示无规则、无可导出规则、部分和全部导出。`execution` 始终为 `not_run`。结果只说明交付范围，不证明测试发生或规则成立。

## 接收方实际发现了什么

实现 `3a8bf767`，独立台架 `2eb71d76`。合并修订 `4ead3aeb` 的[普通版与静态 ORC 版](../experiments/stage170/results.json)在隔离目录中分别导出 Verilog 和 SystemVerilog。接收方没有 Xumi、Python 或原工程，只使用 Icarus、Yosys 及其运行依赖和完整性校验工具。

| 故障 | 测试台沿后首次差异（期望 → 实际） | 检查器沿前首次失败 |
| --- | --- | --- |
| [采样历史](../experiments/stage170/capture.xum)把标志放在最高位 | 第 4 拍，1 → 8192 | 第 5 拍 `low_tag` |
| 禁用采样时丢失清空 | 第 5 拍，0 → 1 | 第 6 拍 `cleared` |
| 第二级误接原始数据 | 第 2 拍，0 → 92 | 第 4 拍 `round_trip` |

最后一条断言需要两拍复位后的历史，第 3 拍沿前还不能检查。这是保留独立引脚预期的原因。交换源码映射时，接收方校验和生产端重建都拒绝了错件；放回原件后恢复。

- 历史队列检查 257 拍、513 个观察点，`low_tag`、`cleared`、`held` 分别判定 1、18、109 次。沿后规则 `direct` 未导出，清单明确标记 `partial`。两级中继检查 260 拍、519 个观察点，`round_trip` 判定 254 次。只给前两拍，四个断言全部未触发。
- 关闭断言时，交付的设计与删除验证块后直接生成的 RTL 逐字节一致。双 RTL、字级和门级 RTLIL 综合前后按相同预期复验；历史队列 42 位触发器、1 个组合单元，中继 16 位触发器、0 个组合单元。这里使用 Yosys 的通用综合，不能从单元数推断器件时序。

## 复测

运行 `cargo test --locked --test rtl_export --test native_properties --test verification` 检查同一次编译的输出、声明中的缺失与不可导出项、拒绝覆盖、过期与恢复。独立下游台架、资源约束和完整输入见[工程入口](../experiments/stage170/README.md)与[预登记](../experiments/stage170/plan.md)。

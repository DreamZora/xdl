# 向下游交付 RTL

只需生成文件时，用 `xdl top.xdl --emit sv -o top.sv`。接收方还要查接口、追到 XDL 原行或独立复验时，导出整个目录：

```sh
xdl export relay.xdl --lib reverse_byte.xdl --format v --out kit \
    --example relay_tb.v --require round_trip
```

这个例子中，`relay.xdl` 在模块末尾声明了 `verify rising(clk) before reset high(rst) { assert round_trip: echo == past(code, 2) }`。接收方在 `kit` 内执行：

```sh
sha256sum -c SHA256SUMS
iverilog -g2005 -tnull design.v
iverilog -g2005 -DXDL_CHECK -s tb -o ../sim design.v checks.v example.v
vvp ../sim
```

- `--example` 复制调用方独立编写的单文件测试台，不执行它。先审阅再运行。这里 `tb` 用 `XDL_CHECK` 控制是否接入 `XdlCheck_round_trip`；宏不是导出器强制的。两级串联后应报告 `PASS 260`。
- `--require` 可重复。必需断言不存在或不支持时，在生成文件之前报 `E_EXPORT_RULE`。查看 `manifest.json` 中的 `signature` 和 `verification.rules`，不要把 `exported` 读作验证通过。检查器连接实际 DUT 的全部同名引脚，在上升沿前读取 `xdl_hit`、`xdl_checked` 和 `xdl_failed`。没有触发、未知位和检查失败分开报告。
- `--format sv` 生成 `design.sv`，Icarus 改用 `-g2012`。综合只读清单中的 `compile_order`。重新导出需新目录；原命令加 `--check` 在生产端核对原件，多余文件也会报 `E_STALE`。

## 让下游直接实例化不同配置

独立模块可试 `xdl export assets/blink/blink.xdl --format sv --parametric --out ip`。在 SV 中用 `blink #(.CLK_HZ(12), .BLINK_HZ(2)) u(.clk(clk), .rst(rst), .led(led));`，释放同步复位后三拍翻转一次。改为 13 则除不尽，下游展开时应拒绝并标出除法位置。用能检查未知模块的模式，不允许把 `XDL_INVALID_...` 当黑盒。

查 `params.json` 的公开参数、派生尺寸、约束及验证样本。`manifest.json` 的 `signature_scope: "default"` 表示端口宽度仅对默认实例成立。不要把参数先传给更窄的 SV 变量再覆盖。此方式不能和 `-P`、`--require` 混用；构造不支持时回到固定配置，按每组实际参数重新导出。

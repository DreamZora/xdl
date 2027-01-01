# 接收方直接改 SV 参数

如果每种配置都能重跑 Xumi，用[固定配置导出](export.md)。若只交付一份设计让 SV 调用方自行改宽度，保留值参数，在签名内写出派生尺寸，给出结构约束和另行验证的范围。

```xumi
module framer[W: pos = 7, const SIZE = W + 1](
    in d: uint[W], in valid: bit, out q: uint[SIZE]
) where SIZE <= 128 @verified(W == 7) {
    drive q = cat(valid, d)
}
```

保存为 `framer.xum`，运行 `xumi export framer.xum --format sv --parametric --out ip`。接收方只能覆盖 `W`。以下测试台存为包外的 `tb.sv`：

```systemverilog
module tb;
    wire [15:0] q;
    framer #(.W(15)) dut(.d(15'd3), .valid(1'b1), .q(q));
    initial begin
        #1;
        if (q !== 16'h8003) $fatal(1, "expected 8003, got %h", q);
        $display("PASS");
    end
endmodule
```

执行 `iverilog -g2012 -s tb -o sim ip/design.sv tb.sv && vvp sim`。15 位超出声明的验证样本，只提示 `N_UNVERIFIED_PARAMS`，仍输出 `PASS`。改用 `.W(128)` 时违反 `where`，展开失败。按 `XUMI_INVALID_WHERE_L行_C列` 查 `params.json`。综合时也应运行 `hierarchy -check`，不能允许未解析模块。

- 每个模块限一个组合或同步单沿块；用 `bit`、`uint`、一维数组和完整的 `array_collect`。把 `if` 的两个分支写成同符号类型、同目标的单条 `let`。
- 有符号算术、存储、时序约束及实例数随参数变化的设计需要具体展开。若有 `E_PARAMETRIC`，按源位置查限制；不能删除保护或时序规则来消除报错。
- 每次改参按实际尺寸接引脚。调用方提前截断、溢出或接错同宽信号，参数检测无法复原原意，须独立检查接收端。

## 在固定层次中保留必需断言

使用具名连接。父模块决定传入的值，子模块自己计算省略的默认值和派生尺寸。以下两段分别保存为 `delay_word.xum` 和 `relay.xum`：

```xumi
module delay_word[W: pos = 8](in clk: clock, in rst: bit, in d: uint[W], out q: uint[W])
where W <= 129 {
    sync rising(clk) reset high(rst) {
        reg saved: uint[W] = 0
        next saved = d
        drive q = saved
    }
}
```

```xumi
module relay[N: pos = 7, const WIDTH = N + 1](
    in clk: clock, in rst: bit, in d: uint[WIDTH], out q: uint[WIDTH]
) {
    sync rising(clk) reset high(rst) {
        inst lane = delay_word[W = WIDTH](clk = clk, rst = rst, d = d)
        drive q = lane.q
    }
    verify rising(clk) before reset high(rst) {
        assert copied: q == past(d, 1)
    }
}
```

运行 `xumi export relay.xum --lib delay_word.xum --format sv --parametric --require copied --out kit`。下游的两个实例必须共用实参和实际信号：

```systemverilog
reg clk, rst;
reg [15:0] d;
wire [15:0] q;
wire hit, checked, failed;
relay #(.N(15)) dut(.clk(clk), .rst(rst), .d(d), .q(q));
XumiCheck_copied #(.N(15)) observer(
    .clk(clk), .rst(rst), .d(d), .q(q),
    .xumi_hit(hit), .xumi_checked(checked), .xumi_failed(failed));
```

- 仿真同时读 `kit/design.sv` 和 `kit/checks.sv`。先复位一个上升沿。释放后第一个上升沿写入数据，第二个上升沿前读 `{hit,checked,failed}`，应为 `3'b110`。从未判定或出现未知位不算通过。综合只读 `design.sv`。
- `N=129` 会使子模块收到 130，违反它的 `where`。按 `params.json` 的 `modules.relay.instances.lane` 追到 `modules.delay_word`；再用 `map.json` 的 `sv_line` 找源文件和行列。修正后重新展开接收端。
- 支持顶层、同步复位、上升沿前采样的端口断言。需检查内部值、其他相位、跨拍响应窗口时用原生验证；不要为绕过 `--require` 而删除规则。

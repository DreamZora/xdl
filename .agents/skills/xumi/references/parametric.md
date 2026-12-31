# 接收方直接改 SV 参数

如果每种配置都能重跑 Xumi，用[固定配置导出](export.md)。若需要一份独立模块交给 SV 调用方改宽度，保留值参数，在签名内写出派生尺寸，给出结构约束和另行验证的范围。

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

- 源码以一个组合或同步单沿模块为界；用 `bit`、`uint`、一维数组和完整的 `array_collect`。把 `if` 的两个分支写成同符号类型、同目标的单条 `let`。
- 有符号算术、子实例、存储、`verify` 或时序约束等需要具体展开。若有 `E_PARAMETRIC`，按源位置查限制；不能删除保护或时序规则来消除报错。
- 每次改参按实际尺寸接引脚。调用方提前截断、溢出或接错同宽信号，参数检测无法复原原意，须独立检查接收端。

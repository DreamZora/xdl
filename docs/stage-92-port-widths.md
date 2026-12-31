# 第 92 阶段　实例实参的 SystemVerilog 位宽

**Xumi 已检查为 8 位的表达式直接接入子模块，仍可能在 Yosys 装配层次时收到端口改宽警告。** [输出器](../src/rtl.rs)和[回归测试](../tests/port_widths.rs)已在 `8896eae0` 修复这条路径。原来的直接连接可继续使用，无需为了下游工具先写一层 `let`。

## 复现和定位

```xumi
// Sub.xum
module Sub(in x: uint[8], out q: uint[8]) { drive q = x }
```

```xumi
// Top.xum
module Top(in d: uint[8], in k: uint[4], out q: uint[8]) {
    inst u = Sub(x = shl(d,k))
    drive q = u.q
}
```

用[发行版 1.0.1](1.0.1.md)的静态程序和修正后的默认构建分别生成 `top.sv`。下表使用 Yosys 0.52，提交 `fee39a32`。只替换 `x` 的实参。

| 实参 | 1.0.1 的 SV | 修正后的 SV |
| --- | --- | --- |
| `shl(d,k)`、`shr(d,k)` | 12 位改为 8 位，退出 0 | 无警告，退出 0 |
| `sar(d,k)` | 16 位改为 8 位，退出 0 | 无警告，退出 0 |
| `bit_at(k,0) ? slice(cat(k,d),11,4) : d`、`cat(slice(d,3,0),k)` | 12 位改为 8 位，退出 0 | 无警告，退出 0 |
| `umul(k,slice(cat(k,d),3,0))` | 12 位改为 8 位，退出 0 | 无警告，退出 0 |
| `smul(k,k)` | Yosys 在 `genrtlil.cc:2132` 检查有符号属性时断言失败，退出 1 | 无警告，退出 0 |

```sh
"$xumi" Top.xum --lib Sub.xum --emit sv -o top.sv
yosys -q -p 'read_verilog -sv top.sv; hierarchy -check -top Top; proc; check -assert'
```

`shl` 展开成选择和拼接。内层切片已有显式宽度，但 Yosys 对直接接入实例的复合表达式有时会沿用切片前的宽度。先赋给 `let shifted = shl(d,k)` 会生成 8 位连线，此时 Yosys 看到的是已定宽的信号。原始警告本身不能证明有效位有错，但自动改宽会掩盖真实接线问题。

## 修改范围

- 在实例数据口上直接为选择、按位运算和拼接结果写出硬件 IR 已确定的位宽。最小例中的 `.x((…))` 变为 `.x(8'(…))`。普通引脚引用、常量、已有定宽的加减和切片不再包一层。
- 乘积仍用完整位宽，操作数保留 `$signed` 或 `$unsigned`。仅在直接接到等宽无符号数据口时让定宽转换处于最外层，由端口接收完整位模式。乘积嵌入其他表达式仍显式转成无符号值。
- Verilog 继续使用已有定宽连线。未改动语言、解释器、硬件 IR、RTLIL 或绑定规则。误将 4 位的 `k` 直接接到 8 位的 `u.x`，依然在输出前得到 `E_TYPE`。

## 复测

从仓库根运行，使用 Icarus 12.0、`vvp` 和上述 Yosys。外部工具测试需显式启用，缺工具时不能计入通过。

```sh
source target/p38/env.sh
export CARGO_TARGET_DIR=target/stage92/port
cargo test --locked --test port_widths -- --include-ignored
cargo test --locked --lib rtl::
cargo test --locked --test rtl_map --test map_cli --test fixed_width --test full_product \
  --test word_ops --test extension_binding --test project_cli --test release_ports
cargo test --locked --no-default-features --test port_widths
```

默认构建共 52 项通过，含专测 5 项。关闭默认特性后仍适用的 2 项也通过。

专测将 13 个 8 位实参和一个单比特实参组合成 105 位输出，包括三种移位、`let` 参考、拼接、条件选择、按位逻辑、等宽与不等宽乘积以及嵌套运算。遍历 `d` 和 `k` 全部 4,096 个组合。独立整数模型分别对照 Xumi 解释、原始 Verilog、原始 SystemVerilog 和两份通用综合后网表。五条路径共 20,480 个完整输出均相符。Icarus 打开 `-Wall`，Yosys 在层次处理和综合后分别执行 `check -assert`。外部命令即使退出 0，只要标准错误有输出也判失败。

映射测试在开启和关闭注释时检查原 `shl` 的源码位置、输入脚和后续输出脚在两种 RTL 中的真实列号。篡改输出脚列号得到 `E_STALE_MAP`。已有工程更新生成的 SV 时，应一同更新映射。这组测试覆盖已知输入的组合逻辑和通用综合，未测器件布局或时序。

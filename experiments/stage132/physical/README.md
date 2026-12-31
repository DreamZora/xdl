# 同一张表能否在一拍内接收两笔写？

**需要两个写者同时推进，选 [dual_port](dual_port.xum)；能接受重试，优先选 [arbitrated](arbitrated.xum)。** 256×16 的行缓冲在 HX8K 上用前者少等 417 拍，代价是多用 2 块 RAM 和 2,365 个打包 LC。两者都是普通 Xumi 试用模块，不依赖厂商包。

```sh
d=experiments/stage132/physical
xumi=target/release/xumi
"$xumi" "$d/dual_port.xum" --events "$d/dual_port.jsonl"
"$xumi" memory "$d/arbitrated.xum"
"$xumi" diff "$d/arbitrated.xum" "$d/dual_port.xum"
```

[七拍例](dual_port.jsonl)在第 2 拍向地址 0 和 255 同时写入 0x1234、0xABCD。第 3 拍两个口都读到 0x1234，同时 A 写低字节 0xBC、B 写高字节 0x56。第 4 拍两路都收到 0x56BC，两个低字节写请求都被拒绝。最后一拍复位后读到 0xABCD3333。把首条命令的源码换成 `arbitrated.xum`，第 3 个事件（第 2 拍沿前）报告 `E_MISMATCH`，`grant` 应为 3，实际为 1。切回双口版恢复。

## 两口共享的约定

- A 占各总线低位，B 占高位。每口一个字地址，宽度取 `$uint_bits(D - 1)`，一个 16 位写数据、一个低位对应低字节的两位写掩码。各口的 `re` 和 `we` 独立；上升沿前的 `grant` 指示该口写入是否被接受。越界、零掩码、停写或复位均无写授权。
- `re` 有效时，上升沿后返回沿前的字，同址也读旧，越界读零。停读保持，写入不受影响。同步高电平 `rst` 清读输出、阻止新写，但保留表和字节归属。它在 `reset none` 域中作为普通输入，仿真使用显式时钟事件。未写过的字节没有初值承诺。
- 仅当两笔有效写的目标字节相交时，`collision=1`。双口版拒绝整对请求，调用方须拆开重发；否则可同时写入，包括同一字的不同字节。仲裁版每沿至多收一笔，两笔都有效时优先上次获准者的另一侧，复位后 A 优先。未获准的有效写请求须保持到接受或复位。读请求不重发。

`dual_port` 的每个写者有两块单写 RAM，各服务一个读者。每字节一位记录最近获准的写者；读时连同数据一并采样，停读时连同选择位一并保持。逻辑表为 4,096 位，四块共声明 16,384 位；另有 512 位归属、4 位采样归属、2 位读有效和 64 位 RAM 读寄存器。它提供真正的同拍双写行为，并非一颗双写宏。仲裁版有两份副本和 32 位 RAM 读寄存器，另用 1 位轮转状态和 2 位读有效。两份副本共用写使能 `accepted`、地址、数据和掩码，`xumi memory` 的 `shared_write_buses` 将 `arbitrated.a` 和 `arbitrated.b` 列在同一组。

## HX8K 上的实际代价

[独立字节表](oracle.py)让两路请求先填满行缓冲，再覆盖高低字节、争用同一地址、独立停读、跨复位后全表读回。两版各接收 1,154 笔写、共 1,540 字节，检查 1,282 次有效读。双口版有 473 拍同时接收两笔，其中 272 拍写同一字的不同字节。56 拍重叠冲突由调用方分两次重发。仲裁版没有一拍同时接收两笔，即使地址不同。

| HX8K-CT256 | 拍数（含重试） | 重试拍 | LUT4 / FF | LC / 硬 RAM | 同域建立估计（MHz） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 轮转仲裁 | 1,429 | 529 | 93 / 65 | 128 / 2 | 229.095 |
| 双口 | 1,012 | 112 | 2,375 / 642 | 2,493 / 4 | 105.742 |

[逐项结果](results.json)使用字级 RTLIL、Yosys 0.52、`synth_ice40 -nocarry`、nextpnr-ice40 0.9-3、相同 93 脚、25 MHz、种子 41、heap、router1。同域建立估计不含 I/O 和保持，不是板级签核。默认进位的另一次双口试跑在 `icebox_vlog -D` 对进位网 n1421 报零驱动，未计作通过；这里对两版都[显式关闭进位单元](../../../docs/stage-101-devices-boot.md)。

映射、布线和打包后解码三路都用原始 iCE40 数字模型逐拍检查读数、授权和冲突。解码后另按实际位置核对每块 RAM 的读写时钟与使能、地址、低有效掩码和写数据。每笔逻辑写在下一沿落到两块硬 RAM，仲裁版每块 1,154 次，双口版每块 577 次，两个实现均共 2,308 次。分别有 4 次和 8 次在复位沿落地，都是前一拍已接受的写。布线网表中 Icarus 将 `q`、`grant` 报为双向，测试台只读不驱动。数字回放不含 SDF。

[XC7 单宏对照](macro/README.md)用同引脚外部 RTL 实际推断出一块 `RAMB18E1`。11 拍源 RTL 和映射后的宏输入均符合预期，但随附模型是黑盒，第 3 拍首次读回失败。此配置只证明映射结构和输入，不能以此换算 HX8K 上的资源或延迟。

## 复测

只核对推断时，显式选择独立的 Yosys 即可。无 Python、仓库和全局包缓存的隔离环境中，以两份 Xumi 和七拍输入验证了仿真、误换仲裁器、恢复、差异与下列两组映射：

```sh
out=$(mktemp -d)
for top in dual_port arbitrated; do
  "$xumi" "$d/$top.xum" --emit rtlil -o "$out/$top.il"
  n=4; if test "$top" = arbitrated; then n=2; fi
  (cd "$out" && yosys -p "read_rtlil $top.il; synth_ice40 -device hx -nocarry -top $top -json $top.json; check -assert; select -assert-count $n t:SB_RAM40_4K")
done
```

完整复测还需 Linux、宿主 Python 3.11+、Icarus 12.0、nextpnr 和 IceStorm（含 `icebox_vlog`），依赖见[第 119 阶段器件复测](../../stage119/device/README.md)。工具重定位后需要 bubblewrap 和 `XUMI_ICE_ROOT`。宿主测试同时验证深度 3 时的越界及部分未知字节，穷举地址对、读使能和字节掩码。双口 1,204 拍、仲裁 1,361 拍，逐位对照解释器以及双 RTL、字级和门级 RTLIL 通用综合前后结果。256 字深路径的引脚日志见各实现目录内的 `chip.trace`。

```sh
out=$(mktemp -d)
python3 -m experiments.stage132.physical --compiler "$xumi" --out "$out/run"
diff -u "$d/results.json" "$out/run/results.json"
```

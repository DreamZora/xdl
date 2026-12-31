# XC7：一个硬块能否承担两路写入？

[外部 Verilog](xc7_pair.v) 固定为 256×16，与 [Xumi 双口表](../dual_port.xum) 使用同一套引脚和读旧合同。Yosys 0.52 的 XC7 综合推断出一个双写硬块，但随附模型无法验证数据落地，**不能据此替代已回放的实现**。

- 异址可同时写两个字。同址写入的字节不重叠时，由逻辑 A 口一次合并写入；重叠则拒绝双方。两路同址读都取 A 的旧值，逻辑 B 的物理读地址翻转最低位，避免依赖宏的同址跨口读写或双写行为。停读时保持输出，宏内部仍有读活动。同步高复位清输出、禁止写入，不清空表。
- `synth_xilinx -family xc7 -noiopad -noclkbuf` 得到一个 `RAMB18E1`（`TDP`，两端均 `READ_FIRST`，读写宽度均 18，用 16 位数据、不用校验位，`DOA_REG=DOB_REG=0`），另有 35 个 FDRE、65 个 LUT、6 个 MUXF。仅统计这份外部 RTL 的映射，不是 Xumi 自动替换、布局布线或时序结果。
- [测试台](bench.sv) 对两份源 RTL 分别核对 11 拍预期。映射后，两侧时钟、使能、地址、字节写选和有效数据均符合 11 拍预期。当前工具互换了端口：宏 `WEA` 对应逻辑 B，`WEBWE` 对应逻辑 A。第 2 拍向 255 和 0 同时写入 0xABCD 和 0x1234；第 3 拍旧值应为 0xABCD1234，实际为 `xxxxxxxx`。Yosys 原版 `xilinx/cells_sim.v` 第 3957–4133 行只有引脚、参数及时序声明，按普通 HDL 读入仍标为黑盒；两路宏输出均为 `zzzz`。需要匹配参数的完整数字模型再验落地和读回。

从仓库根运行，需要本次构建的 `xumi`、Yosys 0.52、Icarus 12.0 和显式模型路径。第三个参数指定新目录。使用上述黑盒时，[复测](check.sh) 在打印宏输入结果后按首差退出 1，保留 `map.log`、`mapped.json`、`model.log` 及网表。

```sh
out=$(mktemp -d)
sh experiments/stage132/physical/macro/check.sh target/release/xumi \
  "${XUMI_ICE_ROOT:-/usr}/share/yosys/xilinx/cells_sim.v" "$out/xc7"
```

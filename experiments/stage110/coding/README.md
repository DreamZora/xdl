# 反射格雷码：编码、译码和独立校验

[convert.xum](convert.xum) 的两个输入互相独立。8 位数值 12 的码字是 10；同一组输入用另一个码字 5，应该译为 6。在仓库根用冻结的试用根运行：

```sh
p=experiments/stage110/coding
echo '{"inputs":{"data_in":12,"code_in":5},"expect":{"code_out":10,"data_out":6}}' |
    target/release/xumi "$p/convert.xum" --library-root "$p/lib" --sim -
```

- [binary_to_gray](lib/trial/binary_to_gray.xum) 对最高位直连，其他每位与相邻高位异或。组合开销为 W−1 个异或。只编码时也可以直接写 `x ^ shr(x, 1)`。
- [gray_to_binary](lib/trial/gray_to_binary.xum) 输出各位分别是从最高位到该位的前缀奇偶性。每级把前缀跨度加倍，最后覆盖全部有效位。W=1 的空移位被综合掉。W=8 时用了 17 个异或、3 级。对面积敏感的短字可以选[串行前缀](explicit/qam.xum)，省去部分异或但可能加长路径。
- 两者参数均为 `W: pos = 8`，输入输出均为 W 位。无额外状态、时钟、握手或副作用，**不能单独用作跨域同步器**。冻结版本用 `@verified` 标记 1～8、17、64、65 和 129 位，其余合法点可继续实例化。W=66 的两个实例均提示未覆盖。旧试用根的解码器在 W=65 时因固定六级被拒绝。

## 回放与成本

核心程序使用 `b9e43c1a` 的默认 release，另测同一编译器代码的 ORC debug 版本。参考脚本需要 Python 3.11+、Icarus 与 Yosys。先按仓库说明准备上述工具。从仓库根运行：

```sh
cargo build --locked --release --bin xumi
python3 -m experiments.stage110.coding --compiler target/release/xumi > target/gray-outputs.json
cmp target/gray-outputs.json experiments/stage110/coding/results.json
cargo build --locked --features llvm-orc --bin xumi
python3 -m experiments.stage110.coding.switch --compiler target/release/xumi \
    --jit target/debug/xumi > target/gray-switch.json
cmp target/gray-switch.json experiments/stage110/coding/switch.json
```

如只核对会话，可省去 ORC 构建和 `--jit`，此时不比较含 ORC 的归档。要验证另一个提供这两个组件的 `std.coding` 根，给两条 Python 命令都加 `--standard 路径`，此时只替换试用调用方的导入键和根，旧实现仍从第 97 阶段的试用根读取。交付检查使用实际导出的源文件路径。

[逐档记录](results.json)按来源独立比较每个输出位：用相邻位差异和字符串前缀奇偶性作为参考，未用编解码相互消去作判据。W=1 至 3 穷举两个端口的 `0/1/x`，W=4 至 8 各端口分别穷举二态；较大点测边界、单热点和随机字。另将每个输入位分别置为未知，并检查全未知输入。合计 1,187 组已知、1,354 组含未知。解释器从[未复位的寄存器](masked.xum)提取部分未知位，逐位核对 `--known-bits`。硬件测试台直接驱动相应引脚。SV、Verilog、字级和门级 RTLIL 在通用综合前后均通过，组合逻辑没有触发器。

[常驻会话记录](switch.json)覆盖上述 12 个配置和 4 个工程配置。每档先变更参数或工程，立即重放，再依次注入 W=0、缺库根并恢复。80 个请求与 16 个干净进程对照，所有成功路径的硬件文本、网表映射、IR、签名和轨迹相同。ORC 在已知输入上通过 1,903 组，129 位输入的 212 组超出引擎范围，单独检查 `E_TARGET`。

[双轴调制](qam.xum)与[存储器地址步进](march.xum)另用递归反射码表判定。故障版将 I 轴接成 Q 轴，或把失效地址接到本地序号，分别在第 1 组和第 2 拍报首差；恢复后重放通过。初次编写显式对照时的 `high`、`low` 与保留字冲突，改为 `axis_i`、`axis_q` 后再对照。完整面积与深度取舍见[第 110 阶段](../../../docs/stage-110.md)。

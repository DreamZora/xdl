# F54　从 native.coding 回放选择与译码

`native.coding` 与 `std.coding` 从同一组源码导出 `XMux` 和 `XOneHotDecode`。这两个模块在[直接试验版](stage-80direct.md)中调用了私有的 `XIndexValid`。旧副本只在 `std.coding` 登记了它。补齐第二份目录的私有声明后，`native.coding` 跑通了原有 87 档参数矩阵。**本次只复测试验库的第二个入口。** 原 RC2 包和[旧归档](../experiments/stage80direct/results.json.gz)保持不变。重用已有题目及判据，不计入新候选的独立验证。

## 同一电路和相同输入

[复测程序](../experiments/stage80native/__main__.py)在临时目录复制核过摘要的 RC2 静态程序，用包内库生成独立试验根，显式传给静态程序和同版 ORC。与旧直接版相比，69 个库文件只有 `native/coding.xum` 内容改变。调用方只把导入键改成 `native.coding`。逐档检查端口、类型、位宽和实际展开 IR。选择器和译码器及其私有实例的逻辑名称均以 `native$coding$$` 开头，实际文件均在试验根的 `std/` 下。检查有效位的实例取相同的 N，译码器的 `XPad64` 取对应地址宽度。

[原矩阵](../experiments/stage80select/library/README.md)覆盖译码路数 1～64、选择路数 1～16 的五位字及原有代表字宽。三值检查枚举下标可能代表的二态地址，逐输出位合并结果。非法地址给全零，部分未知数据按原位保留。对照解释器的 known 掩码与四种输出的各次回放。任一额外未知位或错误的确定位都算失败。

| 检查 | [实跑归档](../experiments/stage80native/results.json.gz) |
| --- | --- |
| 已知输入 | 静态解释器 87 档共 3,692 行，含 855 行非法下标。ORC 85 档共 3,596 行。16 路八位字的 136 位中间值、16 路 65 位字的 1,040 位输入分别触发 `E_TARGET`，这两档只计 ORC 范围拒绝 |
| 逐位对照 | 除 16 路 65 位字外，86 档共 37,932 行，含 3,644 行已知和 34,288 行带 X 的输入。解释器事件与四种输出综合前后均符合独立预期。原始 RC2 的 `std.coding` 解释器归档在同一批输入中多出的 19,146 个未知有效位均已消除 |
| 拒绝和恢复 | 三项零值参数、两项路数超限及直接引用私有模块均被拒绝。选择与译码各有一次反序和一次强制有效的注错。两个引擎均在第 2 行发现反序，在第 4 行发现强制有效，复原后重放通过 |

## 综合成本

Yosys 采用 `synth -flatten -noabc`，统计组合单元和最长组合路径级数。344 个配置全部零触发器，与旧直接版 `std.coding` 逐配置成本相同。下表另与[原始 RC2 的 std.coding 归档](../experiments/stage80select/library/results.json.gz)对照，单位为配置数。两项均没有增加。这里没有测量器件物理时序。

| 格式 | 总计 | 组合单元减少 | 最长路径缩短 |
| --- | ---: | ---: | ---: |
| SystemVerilog | 86 | 60 | 39 |
| Verilog | 86 | 60 | 39 |
| 字级 RTLIL | 86 | 60 | 39 |
| 门级 RTLIL | 86 | 74 | 20 |

## 从仓库根复测

离线检查用 Python 3.11+ 标准库。全量回放还需[固定版 RC2 静态程序和 ORC、Icarus 与 Yosys](../experiments/stage80select/README.md#从仓库根复核)。指定一个尚不存在的输出文件。程序独立重建目录，校验身份和输入，再和旧直接版逐档对照轨迹、成本与诊断。本次两次全量回放生成的压缩归档逐字节一致。

```sh
python3 -m unittest discover -s experiments/stage80native -t .
build=target/p83build/one
python3 -m experiments.stage80native --compiler "$build/dist/kit/xdl" \
  --orc "$build/jit/release/xdl" --jobs 3 --out target/80native-new.json.gz
cmp target/80native-new.json.gz experiments/stage80native/results.json.gz
```

# 第 121 阶段：由一份配置决定通道和实例

在[像素解包](unpack_pixel.xum)里，把 `[5, 6, 5]` 换成 `[5, 5, 5, 1]`，16 位输入不变，输出从 RGB888 变为 ARGB8888。编译器按列表长度增加一路实例，按前缀和移动切片边界。普通编译和解释只需要 `xumi`、顶层和显式传入的子模块。从仓库根试原配置：

```sh
x=target/release/xumi
p=experiments/stage121
"$x" "$p/unpack_pixel.xum" --lib "$p/expand8.xum" --sim - <<'JSON'
{"inputs":{"pixel":1},"expect":{"octets":8}}
{"inputs":{"pixel":63488},"expect":{"octets":16711680}}
JSON
"$x" "$p/keys.xum" --lib "$p/debounce.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"scan":1,"raw":15},"expect":{"filtered":0}}
{"inputs":{"rst":0,"scan":1,"raw":15},"expect":{"filtered":0}}
{"inputs":{"rst":0,"scan":1,"raw":15},"expect":{"filtered":4}}
{"inputs":{"rst":0,"scan":1,"raw":15},"expect":{"filtered":5}}
JSON
```

## 两种独立的修改

- **像素格式。** 列表从低位到高位依次给出蓝、绿、红和可选透明度的位宽。[expand8](expand8.xum) 从分量最高位开始循环取位，取满 8 位；1 位透明度扩为 0 或 255。整个通路只接线。[原写法](explicit/unpack_pixel.xum)要同时改分量数和边界函数：`[0, 5, 11, 16]` 变为 `[0, 5, 10, 15, 16]`。新写法只改顶层一份位宽表，`$offset(WIDTHS, i + 1)` 在最后一路正好给出总宽度。编辑后复用 5 位特化，只重建顶层和 1 位特化。
- **键盘采样。** [keys](keys.xum) 将各键所需的连续采样次数从 `[3, 8, 2, 8]` 改为 `[3, 5, 2, 8, 5]`。每个 [debounce](debounce.xum) 只处理一个已同步的输入位；上升沿且 `scan=1` 才采样，连续 K 个有效样本一致时，在第 K 个采样沿后更新输出。高有效同步复位优先清除输出和未完成的计数。[原写法](explicit/keys.xum)要同时修改键数与阈值条件；新写法只改顶层的次数表。键号 1 和 4（从 0 开始）共享新增的 K=5 定义，各自持有独立状态。K=2、3、8 的特化均复用。

两例的新旧修改都只涉及一个顶层文件。读取配置时，旧版需把数量与函数的条件、末支对照，新版可直接按序核对各项。独立判据仍须掌握像素格式或按键要求，不能仅根据列表生成期望。

## 哪些错误能更早发现

把键号 `i` 误写成 `i + 1`，旧版 `samples` 的末支仍会返回 8，仿真到第 3 拍才报 `filtered` 实际为 2、预期为 4。新版在展开 `keys.key$gen$3` 时即报 `E_CONST`：下标 4 不属于长度为 4 的列表。把硬件信号 `raw` 当下标两版都会在第一个实例拒绝。

调换前两项仍能编译，必须看端口行为。像素的第 2 组输入为 1，错误结果为 4，预期为 8；按键的第 4 拍全部按下，错误结果为 6，预期为 5。脚本检查首差之前的完整轨迹，随后撤销修改，核对原始产物和轨迹。

## 复测与硬件代价

使用 Python 3.11+、Yosys 和 Icarus Verilog。从仓库根运行：

```sh
cargo build --release --locked --bin xumi
python3 -m experiments.stage121 --compiler target/release/xumi > target/constant-lists.json
cmp target/constant-lists.json experiments/stage121/results.json
```

[归档](results.json)用 Yosys 0.52、Icarus 12.0。显式写法另用 `90e451d3` 的默认 release 复测，在 Python 命令后加 `--baseline 旧版程序路径` 可重做跨版本对照。用同一个候选运行两种写法得到相同记录。

[独立判据](cases.py)分别按两种格式的固定位域移位和取掩码，另用每键最近 K 个有效样本的滑动窗口判断按下与释放，覆盖抖动、停采和中途复位。每种写法各 1,516 组。按键从首个复位沿后核对输出，之后每拍同时核对沿前和沿后。[复测脚本](__main__.py)在常驻会话中改动源码，比较热编辑和干净构建的签名、IR、映射、四种输出和逐拍轨迹。每种写法的四档配置均回放 SV、Verilog-2001、字级和门级 RTLIL；RTLIL 由 Yosys 转出 Verilog 仿真，每种格式再回放通用综合结果。

| 配置 | 样本 | 子实例 | 组合单元 | 最长组合链 | 触发器 |
| --- | ---: | ---: | ---: | ---: | ---: |
| RGB565 | 370 | 3 | 0 | 0 | 0 |
| ARGB1555 | 370 | 4 | 0 | 0 | 0 |
| 四键 | 383 | 4 | 45 | 5 | 13 |
| 五键 | 393 | 5 | 58 | 5 | 17 |

四种格式、新旧写法在表中各列均一致。像素另逐位检查综合后输出线对应的输入位。两例顶层 IR 只有引用、位选、切片和拼接，综合前顶层均无选择器。去抖电路内部有运行时选择：`synth -flatten -noabc` 后，四键和五键的门级直出分别有 2、3 个 MUX，另三种格式分别有 8、11 个；同格式下换写法没有增加。组合链按单比特通用单元计级，不代表器件时序。

# 直接读取向量和矩形阵列

[读一个字](pick_2d.xum)时先用 `Grid(words)` 显式标明位串的行列形状。坐标从零开始，第一行的第一项放在最低位。运行时访问 `tile[row][col]` 返回对应元素；越界返回零，另用 `in_bounds(tile, row, col)` 区分无效和选中零。静态坐标越界在展开时拒绝。这些例子都是组合逻辑，没有存储端口、额外周期或状态。

在仓库根用支持数组的开发版运行。两行三列，每个元素两位，低位起对应 0、1、2、3、0、0：

```sh
d=experiments/stage114
target/release/xumi "$d/pick_2d.xum" -P R=2 -P C=3 -P W=2 --sim - <<'JSON'
{"inputs":{"words":228,"row":1,"col":0},"expect":{"value":3,"valid":1}}
{"inputs":{"words":228,"row":0,"col":3},"expect":{"value":0,"valid":0}}
{"inputs":{"words":228,"row":0,"col":0},"expect":{"value":0,"valid":1}}
JSON
target/release/xumi "$d/profiles.xum" --lib "$d/transpose.xum" \
  --lib experiments/stage96/sum_tree.xum --emit sv
target/release/xumi "$d/interrupts.xum" --lib "$d/transpose.xum" --emit netmap
```

## 出了模块，哪些信息还在

- [图像列和](profiles.xum)把数据从 `Grid[R,C]` 转为 `Columns[C,R]` 后才交给[按整列求和的树](../stage96/sum_tree.xum)。列和保留 `W + $uint_bits(R - 1)` 位，另查独立行列坐标所指的像素。与[位串对照](../stage105/profiles.xum)相比，两端仍各自声明布局，不再需要自行给动态选择器接线或传递字宽。只把顶层行列对调时位宽不变，`profiles.xum:10:58` 在例化处以 `E_TYPE` 拒绝。
- [按优先级汇集中断](interrupts.xum)输入按设备分组，返回按优先级分组的请求，另核对当前请求能否清除。按坐标检查设备号和优先级，不能把越界的优先级误当成下一台设备的请求。若故意把有效位中的优先级编号替换为常量零，语法和类型都对，但第 11 组输入中有效位应为 0、实际为 1。
- [温度监测](temperature.xum)使用同一个动态下标分别读取单比特安装标志和补码测量值。与[显式对照](plain/temperature.xum)相比，不再需要位选或重新解释符号。用整数参考检查安装掩码、负极值、−1、零和正极值，以及单元素、65 位、129 位等边界。只将数组元素从 `sint` 改为 `uint` 会在读数输出处拒绝。

[静态转置](transpose.xum)的六档都是纯连线。检查程序从 `lane$gen$r$c` 逆查切片、源码和四份导出的声明，并在综合后检查每一位的实际引脚。例如 3×5 个七位字中，`(2,3)` 的输入位 97:91 接到输出位 83:77。打包后仍只能看到等宽位串。重复读取同一行不会触发类型错误；第 3 组输入中正确转置结果为 3，错误版本为 63。

## 验收与复跑

[检查程序](__main__.py)复用[独立嵌套列表参考](../stage105/__main__.py)并增加有符号传感器参考。20 档共 6,797 组输入，分别核对显式写法和原生数组的冷、热解释结果，四种输出综合前后各回放一次。7 项错误编辑均比较新进程和增量诊断，并撤销恢复；另做 3×5 到 5×3 同总位宽的形状切换和切回。含 X 输入见[未知下标验收](unknown/README.md)，不与二态样本相加。

[首版](initial.json)和[修订版](results.json)中的 `area_depth` 是 Yosys 0.52 `synth -flatten -noabc` 的组合单元数与最长逻辑级数。3×5×7 的单字选择器从 160/5 恢复到显式版的 153/5。完整图像列和还有综合顺序差异：[逐输出追踪](column_cost.py)显示，修订版 V 与 SV 的动态选字和有效位都是 147/5 和 6/4，分别与显式版一致。但五个列和中，V 的第 4 列、SV 的第 3 和第 4 列从 76/12 变为 84/15。字级与门级 RTLIL 没有这项增量。先对每个模块综合再展平的 `modules_first` 对照中，四格式均恢复到各自的显式版成本，也逐项回放了相同输入。这里不推断器件时序。

从仓库根复测，需 Python 3.11+、Rust、Yosys 和 Icarus。基线 `90e451d3`，首版 `ced78469`，修订版 `00059946`。基线仅供旧位串写法使用。以下以当前程序复核修订版；可在独立目录以同样命令构建首版，再对照 `initial.json`。

```sh
set -eu
work=$(mktemp -d)
git archive 90e451d3 Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$work"
cargo build --release --locked --bin xdl --manifest-path "$work/Cargo.toml" --target-dir "$work/target"
cargo build --release --locked --bin xumi
python3 -m experiments.stage114 --baseline "$work/target/release/xdl" \
  --compiler target/release/xumi > "$work/arrays.json"
cmp experiments/stage114/results.json "$work/arrays.json"
python3 -m experiments.stage114.unknown --compiler target/release/xumi > "$work/unknown.json"
cmp experiments/stage114/unknown/results.json "$work/unknown.json"
```

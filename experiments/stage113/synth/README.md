# 比较两份 Xumi 的通用综合结果

`xumi diff` 比较逻辑结构。如果要知道新增逻辑是否留在综合后的电路里，从仓库根运行以下可选工具。需要开发版 `xumi`、Python 3.11+ 和 Yosys，综合不调用 ABC，无需器件包。

```sh
cargo build --locked --release --bin xumi
d=experiments/stage113/synth
python3 -m experiments.stage113.synth "$d/axis/old.xum" "$d/axis/new.xum" \
  --compiler target/release/xumi --lib "$d/axis/sample_word.xum"
python3 -m experiments.stage113.synth examples/storage/ram.xum examples/storage/ram.xum \
  --old -P D=3 --new -P D=5
```

- `structure` 是原生命令的 `xumi-diff-v1` 输出。两个顶层文件之后的输入选项默认用于两端；`--old`、`--new` 分别切换到单端配置，不能重复覆盖公共参数。用 `--library-root` 显式传入库根。测量期间要保持两份工程及依赖不变。
- `synthesis` 记录 Yosys 版本、命令、两份实测及新减旧的 `delta`。分别用相同参数生成 SV，在空目录执行 `synth -flatten -noabc`、结构检查和环路检查。触发器位数、锁存位数与单比特组合单元分列。最长组合链按每个组合单元一级计算，触发器与锁存器切断路径。
- 这些不是 FPGA 的 LUT 或布局后频率。通用综合把存储器展开为触发器和逻辑；结构检查中的 RAM 位数不能与综合后的触发器位数相加。测量失败会非零退出，不能当作零成本。

## 核对资源数字和行为是否一起变化

[独立预期](oracle.py)在首版 `bb83288a` 登记双轴命令和组合寻址，另以数组模型核对 RAM。[实测结果](results.json)使用 Yosys 0.52、Icarus 和 vvp 12.0。核对的是本次计数使用的同一份 SV 和同一次综合导出的 Verilog，不用 Xumi 解释结果生成期望值。

```sh
python3 -m experiments.stage113.synth.check --compiler target/release/xumi > target/diff-synth.json
diff -u experiments/stage113/synth/results.json target/diff-synth.json
```

- [双轴控制](axis/old.xum)：两个实例共用一份采样定义。只在 [pan 支路插一级](axis/new.xum)，位宽 8，FF 由 17 增至 25。257 拍中核对 513 个沿前后时刻，第 2 拍沿后 `pan_cmd` 应随使能到达 37，新版仍为 0。`tilt_cmd` 与 `execute` 没有一起延后。把原文件改路径、仅加注释后，两个层次都应不报变化。
- [地址选择](address/old.xum)：三位地址、三位偏移，全 1,024 组。[交换同宽数据源](address/new.xum)与[增加一次异或零](address/equivalent.xum)都仍是 12 个组合单元、5 级。前者第 17 组输出从 1 变成 0，后者全部相同。异或零让 IR 运算数和结构深度均从 2 增到 3，却在综合中消失。资源不变不保证正确，逻辑图有差别也不表示硬件开销增加。
- [读旧值 RAM](../../../examples/storage/ram.xum)：深度从 3 改到 5，逻辑存储从 24 增至 40 位；加上 8 位读寄存器，综合后分别为 32 和 48 位触发器。组合单元从 67 增至 110，级数从 5 增至 8。检查初始化写入、同址掩码更新、停读、复位禁止写入和全表读回，分别为 17 和 27 拍。

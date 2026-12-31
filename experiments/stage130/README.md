# 裁一行、更新一项，再对整行求和

[示例](row_sum.xum)从 2×3 的四位数阵列中取第 1 行。输入 `6636321`（十六进制 `654321`）的两行是 `[1,2,3]` 和 `[4,5,6]`。把列 1 的值改为 9 得到 19；列 3 越界，保留原行，结果为 15。两组输入相互独立。

从仓库根执行，只需默认构建的 `xumi` 和显式指定的 Xumi 源码：

```sh
d=experiments/stage130
target/release/xumi "$d/row_sum.xum" --library-root "$d/lib" --sim - <<'JSON'
{"inputs":{"samples":6636321,"repair":9,"column":1},"expect":{"total":19}}
{"inputs":{"samples":6636321,"repair":9,"column":3},"expect":{"total":15}}
JSON
```

[试用库](lib/trial/arrays.xum)中的 [`trial.arrays.sum_tree`](lib/trial/sum_tree.xum) 也可单独调用。在模块外写 `import trial.arrays`，在模块内声明 `array Terms[N]: uint[W]`，把同名同形的数组传给 `arrays.sum_tree[N=N,W=W](terms=values)`。总和从实例的 `total` 读出。N、W 都是正整数，另受数组总宽和静态展开预算限制。只对下表中的参数标注了 `@verified`。

输出无符号，宽度 W + ⌈log₂ N⌉。树的叶子编号为 N 到 2N−1，较浅的叶子补一个高位零。每对兄弟以相同宽度做 `+&`，保留进位。共 N−1 次加法、最长 ⌈log₂ N⌉ 层加法；N=1 直通。全程组合，无寄存器、握手、时钟或写入副作用。需要固定采样点时在外面加寄存器。另见[两路写回的寄存器组和静态图像裁切](public/README.md)。

## 复测与代价

宿主复测用 Python 3.11+、Yosys 0.52、Icarus Verilog 12.0、vvp 和 Linux 的 bubblewrap。用户编译和仿真不需这些工具。第一条命令检查最小语义，第二条复核[两个公开工程](public/__main__.py)，第三条运行[归约树和隔离检查](./__main__.py)。

```sh
cargo test --locked --test arrays --test array_updates --test payload_types
python3 -m experiments.stage130.public target/release/xumi
python3 -m experiments.stage130 target/release/xumi
```

下表是编译器 `e145066f` 的整条 `row_sum` 路径，含动态修补。宿主先维护独立的数值列表，再求和；每个地址码包括全零行、最大行和 16 组随机数。七档 720 组的解释、两种 RTL 和两级 RTLIL 综合前后均与独立预期一致。Yosys `synth -flatten -noabc` 得到的组合单元数 / 最长逻辑级如下，均为零 FF。

| N × W | 输入组数 | Verilog、SV、字级 RTLIL | 门级 RTLIL |
| --- | ---: | ---: | ---: |
| 1 × 1 | 36 | 1 / 1 | 1 / 1 |
| 2 × 3 | 36 | 18 / 6 | 14 / 5 |
| 3 × 4 | 72 | 54 / 11 | 41 / 11 |
| 4 × 1 | 72 | 19 / 7 | 19 / 7 |
| 5 × 7 | 144 | 194 / 22 | 133 / 18 |
| 9 × 8 | 288 | 418 / 25 | 294 / 22 |
| 3 × 65 | 72 | 1,018 / 27 | 590 / 72 |

树平衡只控制加法的级数。3×65 仍有两层宽加法，[直接门级的进位](../../src/rtlil/bits.rs)逐位传递，最长组合路径明显比交给综合器展开的字级加法长。表中级数不代表器件频率。

第三条命令还在无 Python、仓库和全局库的隔离环境中运行三个工程，只挂载程序、基础运行库和显式工程源码。把第二处写坐标固定为 3 时拒绝，恢复后两拍的沿后结果正确；省略 `--library-root` 时找不到 `trial.arrays`，传入后可仿真。三个工程的四种硬件输出逐字节与宿主相同。

可选 [LLVM ORC](../../docs/stage-7d3.md#动态构建)：`LLVM_CONFIG=llvm-config-21 cargo build --locked --features llvm-orc --bin xumi --target-dir target/orc`。将本页和[公开示例](public/README.md)里的 `target/release/xumi` 换成 `target/orc/debug/xumi` 并在 `--sim` 前加 `--engine orc`。默认参数的六组示例均由 ORC 执行；`row_sum -P W=65` 的 `terms` 为 195 位，超出 ORC 单值 128 位上限，返回 `E_TARGET`，改用默认解释器。

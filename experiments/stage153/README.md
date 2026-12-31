# 第 153 阶段：配置矩阵

基线 `18f0c1b2`。同一根清单新增 `[[config]]`。直接构建仍用原根入口。预登记判据：

- [控制互连](control/)：多主竞争、等待和拒绝，只有完成的访问有副作用。改共享叶与单实例，另将专门的首端点换成外部 IP。
- [多银行阵列](banks/)：每个有效采样沿以旧系数累加。检查共享特化不共用实例状态，按地址改系数、同拍换值和分组边界。
- [变长流](stream/)：每帧末项和保留符号需要两次交付，其他一次。阻塞时保持，复位撤销在途项，每笔按序核对。宽度与弹性级数独立改变，另测低频反例和展开限额。

每项至少覆盖默认、非规则和压力配置。原生工程命令应执行清单中各项完整预期，比较每档与首档的结构差异。重复运行、单独修改一项、修改共享输入、错误后撤回都与独立重建对照；无效配置不给部分成功的缓存和报告。原版尚不接受矩阵声明或批量命令。真实工程的运行规模、独立容量压力、首个观察到的失败和未验证范围分开记录。

## 构建、验证和导出

从仓库根执行。以下只需要普通 `xumi`。矩阵按根清单的声明顺序执行，首项为比较基准，输出包含逐单元检查数和结构差异。

```sh
x=target/release/xumi
"$x" project experiments/stage153/control/xumi.toml --matrix
"$x" project experiments/stage153/banks/xumi.toml --matrix
"$x" project experiments/stage153/stream/xumi.toml --matrix
"$x" project experiments/stage153/banks/xumi.toml --config irregular --emit sv
```

[配置与报告格式](../../docs/stage-153.md)说明相邻展开、本次与上次验收以及相对基准三个不同的比较对象。

## 在仓库外重放

主机为 Linux，需 Python 3.11+ 标准库、bubblewrap 与可用的非特权用户命名空间。临时目录只放工程输入和本轮缓存。宿主重新计算各档独立期望；隔离区不挂主机仓库、用户缓存、网络或 Python。静态程序另加 `--static`，连系统库也不挂载。可选的 `--baseline` 传入当时的直接编译器，对照 40 份硬件产物（10 个配置 × 4 种格式）。若后续修改了输出器，请直接按各工程的 `--hardware` 步骤对当次产物做行为复验。

```sh
cargo test --locked --test project_matrix --test native_project --test project_targets
python3 -m experiments.stage153 "$x"
python3 -m experiments.stage153.control "$x" --hardware --scale
python3 -m experiments.stage153.banks "$x" --hardware --scale
python3 -m experiments.stage153.stream "$x" --hardware --scale
```

后三条用 Icarus 12.0、vvp 和 Yosys 0.52 分别解析设计、加载测试台，进行双 RTL 和两级 RTLIL 各自综合前后回放。另有独立的大规模探测，不把受控拒绝计入运行通过。使用带 LLVM 21 的程序时，这三条分别加 `--jit` 同时检查两种引擎；控制工程另验实际外部模块的实例替换和失败恢复。

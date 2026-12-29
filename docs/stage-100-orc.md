# 第 100 阶段　常驻仿真的引擎取舍

**同样的队列接口，能否选用 ORC 还取决于存储实现。** [第 94 阶段的三槽移位队列](../experiments/stage94/xdl/fifo.xdl)和[两级定点乘加](../experiments/stage94/xdl/mac.xdl)均可显式选择 ORC。在相同 17 位、深度 3、允许满槽替换的配置下，改用[原生 RAM 队列](../examples/storage/fifo.xdl)，ORC 在 `fifo.xdl:11:13` 的 `cells` 声明处报 `E_TARGET`。改用默认解释器，完整 256 拍通过，含 74 次满槽替换。存储版另有占用数输出，逐拍单独核对。

## 功能判据

[第 94 阶段预期](../experiments/stage94/spec.py)取 `8007db50`，电路取 `4a5e4b75`。两种电路均以普通解释器、LLVM 构建中的解释器和同构建 ORC 分别核对。首次 2 拍新建计划，换为 2、256、8,192、16,384 拍输入均命中，沿前和沿后逐项与独立模型比较，重放从初态开始。

- 第 1,025 拍既逢 ORC 批次边界，也恰好再次复位。乘加的沿前 `dout` 仍为 337，沿后才归零。把沿前预期改成 336，应当报 `mac.xdl:22:22`。队列沿前是 0，改成 1，应当报 `fifo.xdl:31:28`。三个进程都精确返回 1,024 拍正确前缀、`E_MISMATCH`、错误信号、阶段和向量位置。后续坏行未遮蔽首错。原进程恢复至正确两拍时仍命中计划。
- [八组引擎边界](../experiments/stage100/orc/__init__.py)均在 CLI 和 V1 上先得到明确拒绝，再由调用方指定解释器重试，返回完整轨迹。覆盖未构建 ORC、单钟事件、多个时钟的显式及隐式请求、129 位输入、128 位输入产生 129 位中间值、94 的双域事件桥、原生 RAM。单钟和多钟事件逐项核对首次复位前的未知值。事件桥两种时钟比共 3,072 个事件，覆盖同时沿、反压、停钟和恢复。
- [六轮筛查](measurements/stage-100/orc/pilot/samples.csv)跑了 36 个进程、288 条完整请求，三种角色的六种次序各一次。筛查时有其他任务并发，结果只用于核对流程。筛查的[环境与七组拒绝](measurements/stage-100/orc/pilot/run.json)保留原始范围。随后增加的 RAM 对照在功能入口单独复核。

## 复测

[预登记与命令](../experiments/stage100/orc/README.md)规定了输入、首错、检查范围和判据。普通 release 和可选 LLVM 21 release 的编译器源码同 `728c782b`。本机用 Linux x86-64、Ryzen 9 7945HX、LLVM 21.1.8、Python 3.14.4。从仓库根重建两份程序：

```sh
d=$(mktemp -d)
git archive 728c782b Cargo.toml Cargo.lock build.rs src | tar -x -C "$d"
cargo build --manifest-path "$d/Cargo.toml" --release --locked --bin xdl --target-dir "$d/plain"
LLVM_CONFIG=llvm-config-21 cargo build --manifest-path "$d/Cargo.toml" --release --locked \
  --features llvm-orc --bin xdl --target-dir "$d/jit"
plain="$d/plain/release/xdl"
jit="$d/jit/release/xdl"
python3 -m experiments.stage100.orc check "$plain" "$jit"
python3 -m experiments.stage100.orc report docs/measurements/stage-100/orc/pilot
```

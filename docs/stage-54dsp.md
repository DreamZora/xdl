# 54d　显式选择 UP5K 乘法器与时序模型

[ice40.product 1.0.0](../extensions/ice40/product/package.toml)提供三项可选任务。普通 XDL 编译、仿真和门级输出照常运行。只有调用方显式运行受信任的包任务时才执行脚本。

| 任务 | 包提供 | 工程提供 |
| --- | --- | --- |
| `map` | [硬乘法配置](../extensions/ice40/product/up5k.toml)，调用[通用映射工具](../xdl_tools/mapping/__main__.py)核对符号、位宽、实际输出和资源 | 源码、库、编译器与输出目录。默认要求硬乘法，显式 `--logic` 保留门级对照 |
| `place` | [图检查](../extensions/ice40/product/engine/__init__.py)、[器件与时序策略](../extensions/ice40/product/policy.toml)、[逐脚建立时间计算](../extensions/ice40/product/engine/timing.py) | 映射 JSON、[端口、时钟周期和位置](../experiments/stage54dsp/product.toml)、布局选择与种子 |
| `build` | [配置表生成器](../extensions/ice40/product/nextpnr/library.py)与[独立 nextpnr 补丁](../extensions/ice40/product/nextpnr/up5k.patch) | [固定版源码和依赖](../experiments/stage53db/README.md#复测)、新构建目录。只构建对照程序，保留系统安装 |

## 从仓库根使用

按 [52m](stage-52mapping.md)、[53d](stage-53dsp.md) 准备编译器、Yosys、nextpnr-ice40、IceStorm 和 Icarus。使用独立安装前缀时设置 `XDL_ICE_ROOT`，使工具及其共享库可访问，并提供 `bwrap`。以下使用 Bash，在同一目录制锁和验锁。

```bash
work=$(mktemp -d)
pkg=(python3 -m xdl_tools extensions --extension extensions/ice40/product)
"${pkg[@]}" --write-lock "$work/lock.json"
pkg+=(--locked "$work/lock.json")
"${pkg[@]}" --run ice40.product:map -- experiments/stage51timing/Product.xdl \
  --compiler target/release/xdl --out "$work/map"
"${pkg[@]}" --run ice40.product:place -- "$work/map/mapped.json" \
  --target experiments/stage54dsp/product.toml --layout cluster --seed 41 --out "$work/route"
```

映射与布局命令都可追加 `--check` 在临时目录重建并核对交付。`map` 拒绝覆盖包的 `--target` 和 `--require`。`place` 的 `--target` 选择工程布置，`inputs` 依次为两个操作数的寄存器，`outputs` 为结果寄存器，各总线从低位到高位排列。`auto` 可省略 `[placement]`。`cluster` 使用工程指定的 33 个位置。`dual` 还切换到双 8×8 模式，只读低路。时序达标返回 0，违例保留报告并返回 1，输入或覆盖检查失败返回 2。包管理器会检查锁中的全部文件，项目输入和外部程序摘要见映射和布线报告。

旧 `iceproduct` 命令由薄兼容层转发。[52m](../experiments/stage52mapping/up5k.toml) 和 [53db](../experiments/stage53db/library.py) 中用于比对的三个旧路径通过相对符号链接保留，需要检出时保留链接。新包的清单和所有列出文件均为普通文件，可以独立复制。

## 验证结果与边界

[独立回放](../experiments/stage54dsp/__main__.py)在空目录只安装去掉两个兼容入口的通用工具和包清单列出的文件。包路径含空格。工具工作目录没有 `experiments/`。篡改时序策略或构建补丁均在分发前拒绝。恢复后可在相同相对布局的另一工程验锁。补码周期改为 19,999 ps 在布线前触发 [50 MHz 限制](stage-53db.md#寄存器模式的可见范围)。将纯 LUT 结果送给硬块布局器也会拒绝。

- [四份映射](../experiments/stage54dsp/results.json)复现 52m 的无符号和补码结果。各有 32 个寄存器，字级用 1 个硬块，门级用 147 个 LUT4。
- 30 份布线的网表、ASC、原始报告、SDF 和逐路径文件均和 [53d](../experiments/stage53dsp/results.json) 一致。工程配置重新编码，`setup.json` 只有工程输入摘要变化。原版原生频率表仍为空，逐脚检查和隔离 nextpnr 在相同舍入下对齐 6,880 条路径及 480 个捕获端点。
- 种子 41 的六份新布线用[原始器件模型](../experiments/stage53dsp/routed.py)各跑 65,536 对输入。Verilog-2005 全部匹配，交换两位有 97,925 次差异。SystemVerilog-2012 冷启动的无符号 812 次和补码 1,172 次差异仍按每图单列，见 [53io](stage-53io.md)。

| 布局 | 20 ns 建立时间裕量，单位 ps | 达标图数 |
| --- | --- | ---: |
| auto | 无符号 −4,024 至 −178，补码 −1,539 至 −518 | 0/10 |
| cluster | +3,873 | 10/10 |
| dual | +5,723 | 10/10 |

结果限于单个同符号 8 位乘法、完整 16 位输出、输入输出外置寄存器和共同主钟。仅核对内部数据路径的建立时间。保持时间、外部接口、复位恢复、寄存器模式的器件内部路径与实板均未签核。隔离构建覆盖的十种模式及其边界见 [53db](stage-53db.md)。

## 复测与交叉检查

```bash
python3 -m unittest discover -s experiments/stage54dsp -t .
python3 -m experiments.stage54dsp --out "$work/replay" --compare
model="${XDL_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v"
python3 -m experiments.stage53dsp.routed --build "$work/replay" --model "$model" \
  --out "$work/pins" --compare
python3 -m experiments.stage52mapping --compiler target/release/xdl --compare
```

在已准备 53db 源码和依赖的环境中继续。若使用系统 Boost，可去掉 `--prefix`。历史比较命令允许替换编译器与重新构建的布线器二进制摘要，仍核对归档中的结果。原实验数据保持不变。

```bash
old=target/p53/db
"${pkg[@]}" --run ice40.product:build -- --nextpnr "$old/nextpnr" \
  --icestorm "$old/icestorm" --prefix "$old/deps/usr" --out "$work/rebuild" --jobs 6
patched="$work/rebuild/build/nextpnr-ice40"
python3 -m experiments.stage53db --compiler target/release/xdl --icestorm "$old/icestorm" \
  --patched "$patched" --out "$work/db" --compare
python3 -m experiments.stage53dsp --compiler target/release/xdl --patched "$patched" \
  --out "$work/dsp" --compare
python3 -m experiments.stage53dsp.faults --build "$work/dsp" > "$work/faults.json"
cmp "$work/faults.json" experiments/stage53dsp/faults.json
```

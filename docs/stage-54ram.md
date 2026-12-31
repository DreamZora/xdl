# 54d　通过独立扩展验证 HX1K RAM 和引脚

**两个包都能随工程搬移。** [`ice40.ram`](../extensions/ice40/ram/package.toml)提供单块映射和初值反查，[`ice40.io`](../extensions/ice40/io/package.toml)提供原始模型的四态引脚回放。工程显式选择包、设计、仿真方言和预期。两个包不导入 `experiments`。旧 `xumi_tools.iceio` 仅保留导入及命令兼容，新调用使用扩展分发器。

## 直接调用

Python 3.11+，已构建的 `xumi`，按 [52m](stage-52mapping.md) 配置 Yosys 0.52 和 ABC。以下结构检查使用未指定镜像的标准库，`known_bits` 按实际配置计算。独立脚本与模型只在明确请求后运行，请使用可信输入。

```bash
w=$(mktemp -d)
python3 -m xumi_tools extensions --extension extensions/ice40/ram \
  --extension extensions/ice40/io --write-lock "$w/devices.lock"
tools=(python3 -m xumi_tools extensions --extension extensions/ice40/io \
       --extension extensions/ice40/ram --locked "$w/devices.lock")
"${tools[@]}" --run ice40.ram:map -- experiments/stdlib/std/XMaskedReadOld.xum \
  -P W=16 -P D=256 --compiler target/release/xumi --out "$w/map"
"${tools[@]}" --run ice40.ram:inspect -- "$w/map/mapped.json" --top XMaskedReadOld
```

`map` 固定[目标配置](../extensions/ice40/ram/hx1k.toml)和硬块请求，沿用[通用映射](../xumi_tools/mapping/__main__.py)的镜像、库、参数和 `--check` 重新构建。只接受一个 256×16 的 `read_old` 存储，要求映射到一个 `SB_RAM40_4K`。显式 `--logic` 选择普通门级对照。不自动回退，不替工程选择读新值旁路。

`inspect` 读取平坦映射网表，检查块数、读写模式、共同的上升沿时钟、端口方向和位数，以及 16 个读数据网络是否独立。加 `--image 文件` 可将物理初始化字段逐位对照逻辑地址顺序的 256 行十六进制字，每行 1～4 位十六进制数字。缺少镜像时只计已知位，X 保持未知。上面的标准库实测为 `image_checked=false`、`known_bits=0`。该步骤不能单独证明源码绑定、掩码逻辑、功能或时序。

## 与原工程逐项核对

[隔离驱动](../experiments/stage54ram/__init__.py)新建只含通用命令入口、扩展解析、工程工具和映射器的宿主目录，排除实验和旧兼容入口。将两个包分别复制到 `vendor files/memory` 和 `devices/pin adapter`。写锁后搬移整个工作区、交换参数顺序，再通过显式任务名调用。修改配置或探针时，锁在适配器执行前拒绝，恢复后可重放。[归档](../experiments/stage54ram/results.json)包含两个包的文件摘要、三个基线身份和 30 份完整引脚报告的摘要。第 66 阶段用 `ice40.ram` 1.1.0 重跑，两个包的锁定文件从七个增至十个，映射、引脚回放与故障结果均未改变。

| 对照 | 复验结果 |
| --- | --- |
| [52m 映射](stage-52mapping.md) | 同一带初始化的工程分别构建、重新检查、仿真。硬块 1 个、121 个触发器、120 个 LUT4。门级无硬块、4,160 个触发器、8,099 个 LUT4，超过 HX1K 容量。两份映射网表各 1,540 拍、3,079 个观察点与模型一致 |
| [52R 配置与物理轨迹](stage-52ram.md) | 重用既有 39b 布线目录，重跑六份映射、布线与位流回放、初值反查、掩码穷举和 18 次注错。六份共 36,864 个初值位，每块 524,288 组控制组合。三份 256 深度的原网表再用新包各查 4,096 位。三份 512 深度的双块网表在单块接口均拒绝 |
| [53io 引脚](stage-53io.md) | 旧入口和新包逐份报告按字节相等。每种语言模式下六份长短轨迹共 166,368 拍、332,724 个双字观察点。`verilog-2005` 全部匹配，`systemverilog-2012` 每份短、长轨迹仍各有 94、822 个异常位样本。另六份错误写入均在第 5 拍沿后拒绝 |

八项负测覆盖替换目标、替换硬块请求、直接请求 `read_new`、请求 512 深度、错误镜像、把纯逻辑报告为硬块、配置变更和探针变更。镜像第 173 字第 11 位翻转定位到 `INIT_A[221]`。所有失败都保留原判据。扩展锁覆盖包内文件，模型、输入和工具摘要另由任务核对。

52R 中的三种写法与两档深度超出本次单块映射接口的保证范围。手写旁路、试验转发、掩码写碰撞、同址保持和下游采样仍由原工程验收。保留默认写法四个放置失败。新映射没有重新布局或时序签核。原始六份布线的建立时间只按旧 SDF 和数据路径复查，25 MHz 预算、引脚、种子和下游寄存器留在工程。未做延迟反标或实板验证。

## 重放与验收

在[52R 的重建步骤](../experiments/stage52ram/README.md#从仓库根复现)之后，复用同一个 `$p`、三份已构建编译器以及 `rebuild`、`check` 目录。52R 比对历史归档时单列编译器摘要差异，54d 首次复测使用的默认、SV 转发与字级转发程序分别为 `9078f48c`、`87039a38`、`2d3f5c5e` 开头。[54f](stage-54.md#合并复测)用 `d5135836`、`a8341516`、`8ea5633b` 重建 39b 并完整复跑，扩展报告逐字节一致。各步均需新输出目录。模型为原始 `cells_sim.v`。

```bash
model="${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v"
python3 -m experiments.stage53io --build "$p/rebuild" --model "$model" \
  --out "$p/check-io" --jobs 6 --compare
python3 -m experiments.stage54ram --build "$p/rebuild" --ram "$p/check" \
  --io "$p/check-io" --compiler "$p/default/release/xumi" --model "$model" \
  --out "$p/moved" --jobs 6 --compare
python3 -m unittest discover -s experiments/stage54ram -t .
```

单独对比一份冷启动时可在上述环境中继续执行，使用经过独立数组模型核对的原始预期。方言影响整个仿真单元，需要 SystemVerilog 语义的设计不可自动切换。

```bash
d="$p/rebuild/256_forward_sv"
python3 -m xumi_tools extensions --extension extensions/ice40/io \
  --run ice40.io:replay -- --mode verilog-2005 --model "$model" \
  --netlist "$d/routed.v" --bench "$d/bench.sv" --input "$d/stimulus.txt" \
  --expected "$p/check-io/256_forward_sv/base/expected.log" --out "$p/one"
```

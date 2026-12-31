# 第 39、40 阶段联合验收

**默认输出策略、语法和标准库保持不变。** 当同步读新值使目标 RAM 退化成寄存器时，可独立试用[字级 RTLIL 转发](stage-39a.md)和[双 RTL 转发](stage-36d.md)。65 位选择器在保持两拍和 2 ns 时钟预算的条件下通过了两种网表的三角检查。带停顿和取消的调用者已经通过功能检查，完整调用者还要单独测时序。

## 如何选用读口

| 需要做的决定 | 可复查的证据 | 使用建议 |
| --- | --- | --- |
| 整字或掩码写，要求同址读新值 | [39a 的 16 组矩阵](stage-39a.md)中，256 × 16 位的两份字级输出都由 4,112 个触发器变成一块 RAM 加外围逻辑。另 14 份产物逐字节不变 | 先查目标综合结果。默认双 RTL 已能推断整字 RAM，带掩码时可另试双 RTL 开关。直接门级按定义展开 |
| 关读、部分未知与初始化 | [四态](stage-39four.md)覆盖 931,242 拍。[两份解码位流](stage-39chip.md)各通过 10,899 个样本，单比特初值错误能被发现 | 保留完整选择表达式。用数字模型验证实际配置，未知控制另用四态测试台。见 [F31](language-feedback.md#f31-读使能未知时的综合差异) |
| 小存储和跨块存储 | [HX1K](stage-39b.md) 深度 8 的字级转发从 460 LC 降为 224 LC，用掉一块 RAM，下游路径从 2.975 增至 6.065 ns。深度 256、512 的四组默认配置放不下，其他 11 组完成布线和位流回放 | 不能只按深度选择。要把现有 RAM 占用和下游寄存器纳入预算，另测普通 Xumi 手写旁路 |
| 换器件 | [ECP5](stage-39ecp.md) 的 19 组原映射与 6 组禁用块 RAM 后的映射通过数字仿真。深度 512 时字级转发减少 178 个组合单元，增加 34 个触发器 | 另外 6 份原始块 RAM 映射中的 `DP16KD` 是黑盒，只有资源和路径数据。不能据替代映射宣称这 6 份功能已验证 |
| 换调用者 | [采集查询和波表合成](stage-39c.md)共 4,368 拍，错读旧值分别在第 258 和 259 拍检出。[独立组包器](stage-39hold.md)在 4,735 拍中完成 1,122 项，六份解码位流通过 | 两个调用者只做映射。组包器实测少用 402～455 LC，CRC 数据路径慢 1.085～1.820 ns。保留显式选择，见 [F30](language-feedback.md#f30-同步读口的推断与硬件代价) |
| 改善编辑反馈 | [本机 300 个样本及补测](stage-39cost.md)显示字级试验多输出 2,129 字节，首次导出配对差值中位数增加 12～16 µs。解释器计划不随输出器切换 | 仿真与后端独立决策。不可把两套二进制之间的时间波动归因于硬件模型变化 |

[存储合同](storage.md#ram-端口与冲突)说明关闭读口、复位和同址更新。字级读新值的原始状态多 3W+2 位，组合逻辑延伸到读口之后。验证目标时要检查真正接收数据的寄存器。没有从这些结果推导通用面积阈值、功耗、硅上初态或实板频率。

## 两拍核心与有流控的调用者

[40a](stage-40a.md) 保持 35b 的 8×9 合并源码不变，选择映射脚本的 `size` 方案。SG13G2 三角、字级和门级、三种映射合计 38,412 项检查。入选方案慢角最差建立裕量分别为 +0.290821、+0.249709 ns，面积较原两拍映射分别增加 1.11%、0.13%。局部路径仍有退化，没有新增违例。该选择仅用于这项工程。

[40b 分派器](stage-40b.md)预留四个名额，在下游持续就绪时连续 2,211 拍每拍交付一笔。两拍方案沿 n 接受、n+2 沿后可见、最早 n+3 沿交付。三拍备选相应为 n+3 和 n+4。两种方案均重放 8,792 个事件，核对解释器及四格式综合前后，另做 24 次有界二态检查和 12 个反例。两拍含 594 个触发器，三拍 677 个。反压从 `ready_out` 组合传到 `ready_in`，核心时序结论不覆盖该路径。

[生成带锁工程](stage-40b.md#生成绑定后的工程)时只选一次归约方式。完整模板的四格式回放与生成工程的解释器回放分开记录。生成工程用 `--full` 同样覆盖完整轨迹。改参数、换核心、强行重锁分别触发 `E_CONSTRAINT`、`E_LOCK`、`E_MISMATCH`。手动拼接同接口模块仍可能错拍，见 [F32](language-feedback.md#f32-层次调用的响应拍数错配)。

## 合并验收

从 `cc77323` 开始，字级试验实现见 `db05971`，存储结构复测见 `1b993e4`，跨版本核对见 `b04953d`，带锁完整事件复测见 `c03c537`。工具为 Linux x86-64、Rust 1.99、Python 3.14、Yosys 0.52、Icarus 12.0、OpenSTA 2.0.17，组合版链接 LLVM 21。

| 构建 | 程序摘要前缀 | Rust 常规 + 显式补测 | SV / V / 字级 / 门级改变组数 |
| --- | --- | ---: | ---: |
| 默认 | `d7c506d0` | 351 + 10 | 0 / 0 / 0 / 0 |
| 双 RTL | `03e4d25d` | 351 + 10 | 16 / 16 / 0 / 0 |
| 字级 | `001777a7` | 351 + 10 | 0 / 0 / 17 / 0 |
| 两开关与 ORC | `c523ca09` | 370 + 10 | 16 / 16 / 17 / 0 |

- [8b 硬件回放](../experiments/stage8b/hardware/README.md)每套编译器的四格式各核对 66 个正常配置、12,621 拍和 8 个故障，覆盖综合前后。改变组数包括 15 个正常掩码配置和同址碰撞故障。字级另含去掉掩码的整字故障。两开关并用时各输出与单独启用者逐项相同。未改变故障的首差和采样结果。组合版的硬件回放不代表 ORC 支持 RAM。
- [联合核对](../experiments/stage40/verify.py)对 36c、39a、39c、40a、40b 的新实跑结果逐项对照原归档。只按本次真实程序和依赖报告重算输入摘要，不放宽硬件、故障或路径检查。见[本次摘要](../experiments/stage40/merge.json)。39b、保留工程及四态、位流的独立测量保留各自报告中的程序身份。
- 默认与字级版本均通过第五阶段 52 项检查和补测。四种构建的 Clippy 均无警告，格式检查通过。在干净副本重建默认程序并逐字节比较。[最终实验回归](../experiments/stage40/results.json)覆盖 449 个模块、1,899 项测试，无跳过和失败。真人评审暂不排期。器件证据限已核对的数字模型，无上板结论。

## 从仓库根复测

准备 [SG13G2 三角模型](../experiments/sta_probe/ihp/README.md#复现)、LLVM 21、Icarus 与 Yosys。每种构建独占一个目录。若只使用字级选项，只需下面的 `word` 构建，可由 `--emit rtlil` 直接导出。

```sh
set -eu
mkdir -p target
d=$(mktemp -d target/merge40.XXXXXXXX)
both=experimental-ram-forwarding,experimental-rtlil-forwarding,llvm-orc
export XUMI_STORAGE_MCU="$d/mcu.json" XUMI_STORAGE_DIR="$d/inputs"
python3 -m experiments.stage8b.mcu --export "$XUMI_STORAGE_MCU"
python3 -m experiments.stage8b.storage --export "$XUMI_STORAGE_DIR"
for name in default forward word combined
do
  case "$name" in
    default) features='' ;;
    forward) features=experimental-ram-forwarding ;;
    word) features=experimental-rtlil-forwarding ;;
    combined) features="$both" ;;
  esac
  (
    export CARGO_TARGET_DIR="$PWD/$d/$name"
    cargo build --locked --release --bin xumi --features "$features"
    cargo test --locked --all-targets --features "$features"
    cargo clippy --locked --all-targets --features "$features" -- -D warnings
    cargo test --locked --release --features "$features" --test hierarchy_perf --test expansion_limits \
      --test sim_expansion --test timing_preflight --test timing_scale --test storage_mcu \
      --test storage_vectors -- --ignored --test-threads=1
  )
  extra=''
  case "$name" in word|combined) extra=--rtlil-forwarding ;; esac
  python3 -m experiments.stage8b.hardware --compiler "$d/$name/release/xumi" --jobs 4 \
    --json "$d/$name-storage.json" $extra
done
exe="$d/default/release/xumi"
word="$d/word/release/xumi"
for name in default word
do
  python3 -m experiments.stage5 --compiler "$d/$name/release/xumi" --json "$d/$name-5.json"
  python3 -m experiments.stage5.check_extra --compiler "$d/$name/release/xumi"
done
python3 -m experiments.stage36c --compiler "$exe" --jobs 5 > "$d/36c.log"
python3 -m experiments.stage39a --baseline "$exe" --candidate "$word" --jobs 5 \
  --reference "$(tail -1 "$d/36c.log")" > "$d/39a.log"
python3 -m experiments.stage39c --compiler "$exe" --word "$word" --jobs 4 \
  --rtl "$d/forward/release/xumi" > "$d/39c.log"
python3 -m experiments.stage40a --compiler "$exe" --liberty "$XUMI_LIBERTY" --jobs 3 > "$d/40a.log"
python3 -m experiments.stage40b --compiler "$exe" --jobs 4 --compare > "$d/40b.log"
python3 -m experiments.stage40b.proof "$(head -1 "$d/40b.log")" --compare
python3 -m experiments.stage40.verify "$d" --stage36c "$(head -1 "$d/36c.log")" \
  --stage39a "$(head -1 "$d/39a.log")" --stage39c "$(head -1 "$d/39c.log")" \
  --stage40a "$(head -1 "$d/40a.log")" --stage40b "$(head -1 "$d/40b.log")"
python3 -m experiments.stage34 --compiler "$exe" --jobs 6
```

容量、四态和下游路径的完整重建另按各行链接执行。新版本的工具、库和模型摘要不符时先复查差异，不能覆盖已有记录。下一步见[路线图](roadmap.md#第-40-阶段之后)。

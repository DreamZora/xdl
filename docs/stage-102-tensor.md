# 102　可变形状张量阵列

**同一份 Xumi 可以仅改参数，把原始 N5 卷积从 30 个乘加单元切到 56 个。** 两档[整机结果](measurements/stage-102/tensor/n5.json)各自通过 2,100 个 INT32 读回值和 24,576 字节软件布局。相同阻塞规则下，末次写回从第 104,683 拍提前到第 66,034 拍，减少 38,649 拍（36.9%）。代价是多 26 个乘加单元，按有效乘积计的阵列利用率从 100% 降到 85.2%。这是指定输入节奏下的周期数，未测布线频率。

## 哪些电路实际执行了

[预登记](../experiments/stage102/tensor/README.md)固定输入、许可和边界。自写[整机](../experiments/stage102/tensor/design/engine.xum)接收每拍两个向量，令 `std.queues.delay` 同步延迟数据和块首尾标志。[阵列](../experiments/stage102/tensor/design/grid/tensor/panel.xum)将越界行列清零，逐次累加有符号外积，保留每个坐标自己的 32 位状态。接受整块的 K 个向量后，停止上游，等各列依次交付。各[结果银行](../experiments/stage102/tensor/design/spill/tensor/image.xum)在同一个有效沿落地，最后一列握手后才开放读回。同步复位取消在途数据，不预清 RAM。

工程自有 9 份 Xumi 共 197 行，含两份库声明。显式指定 `tensor.compute`、`tensor.results` 和 `std.queues` 三个依赖，按 [15c9a6bb 的标准库](../stdlib/std/queues.xum)合计读入 15 份文件。每档展开 8 个可达特化，最深 4 层，实例数不含根。流水参数 `(W,N)=(90,2)`、`(122,4)` 超出 `delay` 的声明覆盖，命令发出 `NOTICE N_UNVERIFIED_PARAMS` 后继续执行。

| 输入与阵列 | 子实例 | 寄存器 / RAM（位） | 完整回放拍数 | 接受向量对 | 部分和槽 | 写入 / 读回 | 结果元素 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 11×23×13，6×5 | 71 | 1,161 / 4,992 | 265 | 138 | 4,140 | 26 / 26 | 143 |
| 19×31×17，8×7 | 130 | 2,305 / 13,056 | 531 | 279 | 15,624 | 51 / 51 | 323 |
| 84×1375×25，6×5 | 71 | 1,175 / 67,200 | 105,033 | 96,250 | 2,887,500 | 350 / 350 | 2,100 |
| 84×1375×25，8×7 | 130 | 2,316 / 70,400 | 66,309 | 60,500 | 3,388,000 | 275 / 275 | 2,100 |

接受数只算复位后完整任务。部分和槽 = 接受数 × 物理行列数，含必须为零的尾部。6×5 恰好覆盖 84 行、25 列。8×7 的最后行块和列块各只有 4 个有效位置。两边有效乘积均为 2,887,500 个。每次交付整个列向量，窄阵列由三组银行各存两行，宽阵列由八组各存一行。在途复位、输入气泡、输出停顿、最后七拍等待和乱序扫描都计入回放。

[输入适配](../experiments/stage102/tensor/workloads.py)按物理字节顺序还原权重，按空间窗口组装激活。[独立判据](../experiments/stage102/tensor/reference.py)核对每拍全部端口和每个前缀。N5 另按[冻结的直接卷积](../experiments/n5/reference/README.md)计算最终值。首次还原特征把一个平面当作连续的 33 行，首点为 −106,925，预期 −188,432。按原配置在平面间保留 192 字节空隙后吻合。先逐个核对 RAM 的有符号整数，再由软件量化和放置间隙，与独立结果逐字节比较，CRC32 均为 `3d870ff3`。这里采用 NVDLA 的输入；原始总线、控制器和上游片段替换另见 [N5](stage-n5.md)。

## 同宽错误能通过编译，漏写要靠读回发现

[两档编辑记录](measurements/stage-102/tensor/small.json)包含完整诊断和[注错位置](../experiments/stage102/tensor/edits.py)。局部替换把私有乘积由 `smul` 改为无符号全积减去两个高字节补偿。跨包改名把 `row_data` 换为 `stripe`，只改库时 `E_PORT` 指向 `engine.xum:57:13`，补齐调用后通过。两种修改都会拒绝旧映射。恢复旧文件后，四份导出和映射逐字节复原，逐拍重放也一致。改动版的验证限于解释和生成的 SV，下面的综合结果属于完整原版。

| 注错 | 6×5 首差 | 8×7 首差 | 为什么能检出 |
| --- | --- | --- | --- |
| 交换相邻激活源 | 第 4 拍沿后 | 第 6 拍沿后 | `partial` 第 1 位首次出错，复位前的在途任务就能定位 |
| 最终交付前置完成 | 第 232 拍沿后 | 第 473 拍沿后 | 首个阻塞沿 `finished` 已为 1，真正写入应在第 239 / 480 拍 |
| 保留正确的输出握手，但屏蔽最后一次 RAM 写 | 第 253 拍沿前，地址 25 | 第 515 拍沿前，地址 50 | `read_data` 整字未知。只看提交总数、总线数据和完成位都会漏判 |

首稿中的 `step` 是保留字，改为 `update`。复位信号作数据会报 `E_RESET`，因此按同步复位语义让复位沿优先于普通握手，观察者不把复位沿计作交付。去掉结果库根报 `E_IMPORT`，多给一个列块报 `E_CONSTRAINT`。

## 硬件怎么对照

两档小任务用[相同激励](../experiments/stage102/tensor/hardware.py)分别验证 SV、Verilog-2001、字级和门级 RTLIL，四路都做综合前后回放。两份 RTL 单独按相应方言解析；两份 RTLIL 由 Yosys 导出 Verilog 给 Icarus 执行。共 16 次回放、12,720 个沿前或沿后观察点，略去每次初始复位沿之前。全部输出与独立预期一致。下表为 [Yosys 0.52 的逐项统计](measurements/stage-102/tensor/hardware.json)，采用 `synth -top engine -flatten -noabc`，计触发器，不计层次标记。

| 阵列 | SV | Verilog | 字级 RTLIL | 门级 RTLIL | 各路触发器 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 6×5 | 32,696 | 32,670 | 32,670 | 23,716 | 6,153 |
| 8×7 | 68,412 | 68,380 | 68,380 | 51,845 | 15,361 |

RAM 在此流程中全部展开为触发器。SV 比 Verilog 多 26 / 32 个组合单元，差异集中在 AND、OR 与 XOR。门级直出总量更低，但 8×7 的 MUX 从 17,107 增至 21,441。不同逻辑单元的计数不能直接换算器件面积。原尺寸 N5 两档仅做原生解释全程。

复测见[从仓库根运行](../experiments/stage102/tensor/README.md#复测)。开发版解释和导出均来自同一份本地 release 二进制。四个配置没有增加语言特例。实际使用时需要给出整块计数 `X`、`Y`，由 `where` 校验是否恰好覆盖全图。行列与各子实例通过静态生成展开。对本工程，显式参数加结构约束已足以切换物理形状；对漏写和提前完成仍需做时序和存储端的独立检查。

## 103　静态候选复验

以 `7348fd8b` 工程和同版 `target/stage103/final/kit` 的 `xdl`、`stdlib` 重跑。两份小任务 796 拍，N5 两档 171,342 拍。每次都重新产生逐拍预期，解释器全程核对后输出的两份 JSON 分别与 102 归档逐字节一致，包含编辑首错、回退、全部 RAM 扫描及 N5 布局。两种形状的四种硬件输出也逐字节一致，沿用 102 的 16 次外部回放。

从仓库根运行。使用单独的实验目录，只放候选随包标准库。需提前准备上节所述 N5 输入。

```bash
set -eu -o pipefail
root="$PWD"
kit="$root/target/stage103/final/kit"
mkdir -p "$root/target/stage102/tensor"
run=$(mktemp -d "$root/target/stage102/tensor/recheck.XXXXXX")
echo "$run"
git archive 7348fd8b experiments | tar -x -C "$run"
mkdir "$run/target"
ln -s "$root/target/n5" "$run/target/n5"
cp -R "$kit/stdlib" "$run/stdlib"
cd "$run"
for suite in small n5; do
  python3 -m experiments.stage102.tensor --compiler "$kit/xdl" --suite "$suite" > "$suite.json"
  cmp "$suite.json" "$root/docs/measurements/stage-102/tensor/$suite.json"
done
```

接上段同一终端，对照本机保留的 102 产物。宽阵列直接比较当时的导出，窄阵列以当时保留的 `base-xdl` 和窄阵列工程重建导出。缺少这两份历史现场时可用 `python3 -m experiments.stage102.tensor --compiler "$kit/xdl" --suite hardware` 重新执行全部外部回放。

```bash
python3 - "$kit/xdl" "$root/target/stage102/tensor" <<'PY'
import json, sys
from pathlib import Path
from experiments.stage102.tensor.reference import JOBS
from experiments.stage102.tensor.project import FORMATS, prepare
from experiments.stage102.tensor.hardware import export
candidate, old = Path(sys.argv[1]), Path(sys.argv[2])
stats = json.loads((old.parents[2] / "docs/measurements/stage-102/tensor/hardware.json").read_text())
for name in ("narrow", "wide"):
    here = Path(name)
    args = prepare(here, str(candidate), JOBS[name])
    files = export(here, args)
    before = old / "wide-outputs"
    if name == "narrow":
        before = old / "narrow"
        export(before, [str(old / "base-xdl"), *args[1:]])
    for target in FORMATS:
        text = (here / files[target]).read_bytes()
        if text != (before / files[target]).read_bytes() or len(text) != stats[name]["hardware"][target]["bytes"]:
            raise ValueError((name, target))
        print(name, target, len(text))
PY
```

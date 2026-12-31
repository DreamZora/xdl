# 逐路校相与在线校准

阵列把一帧 N 个五位补码样本与所选行的复系数相乘，分别归约实部和虚部。六个源模块分别负责分发、通道、系数 RAM、混频、归约和输出。地址由 D 决定，采样通道 0 在最低五位。每根天线有自己的十位同步 RAM，实部在低五位，虚部在高五位。每个有效上升沿可以同时接受一帧和一笔带位掩码的系数更新。

[原工程](project/beam.xum)和[独立模型](vectors.py)冻结于 `d353070b`，题目和参考解冻结于 `839759f3`。三道修改从各自的起点开始，不累积其他题的改动。

| 任务 | 公开起点 | 通过条件 |
| --- | --- | --- |
| [feature](feature/task.md) | 第 8 拍沿后 `i_sum` 应为 180、实际 196 | 在通道内与 ADC 同步寄存旋转位，每个请求只旋转指定通道。对虚部系数 −16 取反必须保留足够的位数 |
| [fix](fix/task.md) | 以 [start](fix/start/steering.xum) 覆盖原件。第 9 拍沿后 `i_sum` 应为 196、实际 8084（13 位补码 −108） | 同址读写取旧值，后续请求使用合并后的系数。复位不得改写存储 |
| [refactor](refactor/task.md) | 行为已通过；接线检查报 `beam.frame` 不存在 | 分散的样本寄存器移入顶层，整帧同拍采样、同拍保持。原通道内不能留下副本，结果不能多等一拍 |

## 原生重放

在仓库根设 `x` 为开发版程序的绝对路径。下例使用修复题的原生计划，不依赖 Python。第一条模拟应在第 9 拍返回 1；随后审阅、模拟和接线检查均应成功。只在临时副本中覆盖原件。

```sh
x="$PWD/target/release/xumi"
d="$PWD/experiments/stage165/compute"
w=$(mktemp -d)
cp "$d"/project/*.xum "$w/"
cp "$d"/fix/start/steering.xum "$w/"
(
    cd "$w" || exit 1
    set -- beam.xum --lib capture.xum --lib combine.xum --lib mixer.xum --lib receiver.xum
    "$x" "$@" --lib steering.xum --sim "$d/fix/public.jsonl" || test "$?" = 1
    "$x" assist "$@" --lib steering.xum --review "$d/fix/review.json" --path i_sum > base.json
    file="$d/fix/solution/steering.xum"
    "$x" assist "$@" --lib steering.xum --review "$d/fix/review.json" --path i_sum \
        --baseline base.json --replace steering.xum="$file" --full
    "$x" "$@" --lib "$file" --sim "$d/fix/public.jsonl"
    "$x" wiring check "$d/fix/wiring.json" "$@" --lib "$file"
)
```

其他两题直接以原工程为起点。每项的 `case.json` 指定可改文件，将每个文件映射至同题 `solution/` 中的参考稿，使用同题的 `review.json`。三项各有十一拍公开输入。默认 5 路下原工程、修复和重构分别使用 53 位普通寄存器，校相版 58 位；另外均有 50 位读口状态和 200 位 RAM。

## 独立验收和硬件成本

使用 Python 3.10+ 在宿主编排；不把宿主模型用于生成电路。只检解释器与内部观测用第一行，另验 ORC 与四种硬件输出用第二行。第二行要求启用 LLVM 的程序、Yosys 0.52、Icarus 12.0 和 vvp。结果输出至标准输出，工程与清单不写回。

```sh
python3 -B -m experiments.stage165.compute.oracle "$x"
python3 -B -m experiments.stage165.compute.oracle "$jit" --orc --hardware
```

[评分器](oracle.py)按实际覆盖后的完整工程工作，独立检查复位首沿后的值及后续每拍的沿前和沿后值、位宽、实例、寄存器和 RAM 端口。用 `--probe` 读取各实例写脚，再按 `rst`、深度和掩码还原有效写位，由 `xumi replay writes` 与独立接受历史核对。这是逻辑写口的观测，实际综合后另从所有顶层输出来验证。每个可读字均先整字写入。测试含停采、在途复位、越界、零掩码、部分写和同址碰撞，最终按天线和地址逐字读回。

| N × D | 子实例 | 拍数 | 接受帧 / 交付 / 取消 | 写请求 / 非零写 | 部分写 / 同址碰撞 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 5 × 4 | 18 | 198 | 138 / 136 / 2 | 84 / 71 | 33 / 25 |
| 3 × 5 | 12 | 186 | 133 / 131 / 2 | 60 / 50 | 24 / 14 |
| 33 × 3 | 102 | 384 | 217 / 215 / 2 | 164 / 155 | 17 / 13 |

[基线程序](baseline.json)为 `4a0af7b5` 的静态 ORC 构建。原工程等同于修复题的参考解，记录为 `fix`；故障起点 `broken` 按独立的同拍前递模型验证其错误行为，不作为修复通过。四种电路各跑三档，解释器和 ORC 逐拍一致。使用 [RAM 硬件复查器](../../stage143memory/hardware.py)按独立电平序列核对 Verilog、SystemVerilog 和两级 RTLIL 综合前后各一次，共 96 条轨迹。

默认档 SystemVerilog 结果如下。单元来自 Yosys `synth -flatten -noabc`；最长路径是通用单比特图的组合级数，不代表具体器件频率。

| 实现 | 触发器位 | 组合单元 | 最长路径 |
| --- | ---: | ---: | ---: |
| 故障起点 | 303 | 2,828 | 32 |
| 修复后的原工程 | 303 | 2,649 | 32 |
| 逐路校相 | 308 | 2,814 | 37 |
| 集中整帧 | 303 | 2,813 | 30 |

集中采样的逻辑状态位不变，但同样的综合流程实测增加 164 个组合单元，路径少 2 级。直接门级输出上这两份实现均为 1,607 个组合单元、22 级，不能从一种生成路径外推其余格式。

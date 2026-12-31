# 第 163 阶段：哪些错误能通过现有测试

用 `xumi mutants` 给已验收的设计注入改动，先问“现在的测试能发现吗”，再用额外激励或有界求解确认遗漏。以下压机在停采时也必须清空。把清空写进采样使能分支后，公开六拍仍会通过。

```sh
x=target/release/xumi
h=experiments/stage156hold
a=$h/answers/press/review/3
out=$(mktemp -d)
set -- mutants "$a/press.xum" --lib "$a/press_lane.xum" --lib "$h/press/sample_delay.xum" \
    --plan experiments/stage163/priority.json
"$x" "$@" > "$out/report.json" || test "$?" = 1
"$x" "$@" --replay "$out/report.json"
```

第一条分析报告 `missed: ["hold_during_clear"]`，退出 1。看 `mutants.hold_during_clear.probes.stall`：第 5 拍沿后 `yr` 应为 0、实为 14。保留原第 1、3、4、5 拍重新计算参考值，仍在停采清空后第一次恢复采样时出错。第二条命令返回 `reproduced`、退出 0，表示在同一工程中复现了反例。要让日常检查也拦住它，把 [stall 探针](../experiments/stage163/priority.json)移入 `tests`，重新运行分析。

## 如何配置一次检查

计划使用 JSON。以下片段来自上述例子，路径相对计划文件；命令行的源码、`--lib`、`--library`、`--library-root` 和 `--image` 则按当前工作目录解析。

```json
{
  "tests": [{"name":"public","sim":"../stage156hold/press/public.jsonl"}],
  "probes": [{"name":"stall","sim":"../../docs/measurements/ai-edits/guard/press/directed.jsonl"}],
  "mutants": [{
    "name":"hold_during_clear",
    "file":"../stage156hold/answers/press/review/3/press_lane.xum",
    "changes":[["flush ? 0 : (en ? d : sample)", "en ? (flush ? 0 : d) : sample"]]
  }]
}
```

- **参考设计**要满足被测需求。工具先核对原版，若原版已经违反预期、来源或预算，先修正起点。每个变体从同一份原始源码、显式依赖和镜像重新出发；不写源文件。`file` 须是工程中的一份源码。`changes` 是按序应用的文本替换，每次只允许一个匹配。为一个故障插入多条声明时可使用多对替换。
- **检查项**在 `tests` 和 `probes` 间共用唯一名称，不能以 `@` 开头。每项选 `sim` 或 `events` 的 JSONL、[反馈测试台](stage-146.md)的 `bench` TOML、或[有限日历](stage-152.md)的 `calendar` JSON。JSONL 要有预期，最多 100,000 行。公开日历按声明的性质核对；探针日历还会逐位比较所有输出与参考设计。参考未能完成某项检查时，该项标记为 `skipped: "unresolved_reference"`。
- **参数与硬件**按命令行 `-P` 选择主配置，单项检查可用 `"params":{"W":1}` 覆盖指定参数。可在计划顶层加 `"wiring":"wiring.json"` 和 `"limits":{"register_bits":17}`，分别使用[来源合同](stage-150.md)与[结构差异中的逻辑指标](stage-113.md)，只查主配置。寄存器声明位数不代表综合后面积。
- **求解**须显式选择 `--yosys PATH`。在主配置用 [SAT 等价](stage-134-equivalence.md)查额外反例，组合比较覆盖全部二态输入，时序比较在首拍同步高复位后核对第 2～N 拍沿前，`--depth N` 默认 8、范围 2～4096。含存储或多钟时用事件日历，不套用单钟假设。`--timeout` 按秒限定每次日历求解或外部求解进程，默认 120 秒。
- **复现**用原计划、设计和 `--replay REPORT`；至少要有一个实际检出或漏检的变体。源码、镜像、激励、主参数或计划变动后应重新分析。重放从初态复测原始观测、缩减及检出项；保存的 SAT 反例在参考和变体上都要吻合。重放不执行外部工具，不重新证明报告中的等价或有界结论。

## 怎样读结果

`xumi-mutants-v1` 中的 `reference` 是正确对照，每个 `mutants.名称` 下分别列出原有 `tests` 和独立 `probes`。先看 `detected_by`：一个变体即使被多个测试、`@wiring` 和 `@budget` 同时拦截，也只计一次。`exposed_by` 记录额外探针和 `@sat`，不计入原有测试的检出数。查单项报告可以区分已检出但另有超时的情形。

| 变体状态 | 能下的结论 |
| --- | --- |
| `detected` | 至少一个现有检查拒绝了这个可编译变体 |
| `missed` | 现有检查未拒绝，额外探针或求解器已给出具体反例 |
| `equivalent` | 本次仅一个参数配置，SAT 已证明组合输出等价。不能外推到其他参数或物理代价 |
| `invalid` | 未唯一命中、无改动、不能编译或顶层端口不兼容。不能计作检出 |
| `unreachable` | 在给定的有限日历内，输入假设无解或至少一项前提始终不成立。不是全局不可达证明 |
| `bounded` | 在给出的有界检查内未见反例 |
| `unknown` / `timeout` | 未决位、反馈未完成、仅有采样未见差异等不足以判断，或求解超时 |

后三类和无效变体均列入 `unresolved`。整份报告有已证实的漏检退出 1；没有漏检但有未决项退出 3；输入、工具或复现错误退出 2；其余退出 0。缩减定长轨迹时保留首行、原首差行及输入、相位、信号和两侧值，每次按保留输入重算参考预期，最多尝试 128 次。`reduced.rows` 可逐行另存成 JSONL。反馈测试台按保留步骤重新生成应答。缩减不声称全局最短。

## 复核结果

公开基线 `4b171090`，候选 `e6a0d7ef`。两个正确对照未误拒。[公开矩阵与隔离命令](../experiments/stage163/README.md)逐项重现原六拍 6/12、加来源和状态预算 8/12。原三档长验漏停采清空，换定向六拍漏非默认位宽，两组都是 11/12。定向组再加 W=1 检出 12/12。六步 SAT 在默认配置和 W=1 分别检出 9、10 个行为差异。按已知故障设计的定向激励只说明这些具体漏检得到弥补。

[其他原生路径](../experiments/stage163/README.md#反馈显式时钟与求解状态)中，反馈首错从第 12 拍缩到第 4 拍，回执仍是错误的 35；双钟 RAM 高位被覆盖，16 条日历路径有 8 条错误。两条路径均已脱离 Python 与仓库重放。[Rust 回归](../tests/mutants.rs)另核对失效输入、被篡改的反例、恢复、空触发和超时。

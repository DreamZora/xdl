# RC2 后的执行顺序复评

**已纳入[路线图](roadmap.md#rc2-后的执行顺序)，保留阶段编号和验收条件。** 把第 90 阶段的多包解析和第 86 阶段的大工程编辑测量提前。第 87 阶段立即做计数器归因，第 88 阶段优先做四格式交付优化。大工程先提供真实修改任务，优化后再用未参与调优的工程验收。本文记录决策依据，未变更 [RC2 支持范围](../experiments/stage83build/SUPPORT.md)。

## 排序依据

1. 支持范围内出现错算、错绑、错版放行、原件受损或回退失败时，先修复或明确阻断。复查 [RC2 六组记录](stage-83.md)通过。以下编辑问题属于原先排除的多包目录支持，已验收的单工程范围不变。
2. 日常迭代从保存或提交内存修改开始，计到首条有效诊断、修复后的首个正确结果。完整交付另计。当前缺少大工程上这两类任务的使用频率及同口径成本，不给它们套用统一权重。
3. 优先处理多个工程共有、能定位且能独立验证的成本。计数器有重复小幅回退，值得立即分段。将整个 87 放在多包一致性和 88 之前则缺少依据。

## 多包工程的构建与编辑器分歧

用 `4332b874` 的 Linux x86-64 静态程序和同版外置编辑器，在临时目录复制 [PipeAdd 工作区](../experiments/logical_project/workspace/)。保留根工程、两个依赖包及其余精确映射。复制 `normal/` 为 `srcroot/basic/`，只在副本中移除旧锁。分别更改 `low`、`high` 的清单。每组从独立副本运行 `python3 -m xumi_tools project "$manifest" --compiler "$xumi" --write-lock --emit sv`，再用 [LSP 客户端](../experiments/editor/test_server.py) 以同一清单打开 `PipeAdd.xum`，收齐包括未打开文件在内的诊断。

| 两个包如何声明 `basic.ops` | 工程构建 | LSP 观测 |
| --- | --- | --- |
| 各自在 `[libraries]` 精确指向 `../srcroot/basic/ops.xum` | 成功，SV 2,595 字节 | 无诊断 |
| 各自删除该精确键，在清单顶层声明 `library_roots = ["../srcroot"]` | 成功，SV 与上组逐字节相同 | `lib/Leaf.xum:1:8` 报 `E_IMPORT`，指向 high 的清单 |
| 仅 high 保留上述根，low 未声明 | 正确拒绝，指出 Lower 缺少导入 | 同样报错，却仍指向 high |

[编辑器](../xumi_tools/editor/diagnostics.py)在有依赖包时不转发单工程的根，每次检查还要启动独立的 V1 进程。现有[连续编辑](stage-74edits.md)只覆盖三文件、时序与一条仿真结果，常驻计划的复用次数不能代替 LSP 实测。[规模试验](stage-72scale.md)的 99 套 N4b 有 6,442 个子实例，仅 35 份共享定义。[RC2 对 N5](stage-83systems.md)也只重核了历史记录。两类证据都不能回答复杂依赖修改的代价。

先按[每包各自可见的目录](stage-54project.md)核对库身份。不能把目录合并为全工程搜索路径，否则会掩盖第三组故障。在此基础上增加同键异源、未保存冲突、镜像与时序变更、锁失效、关闭和切回。分别核对磁盘快照和相同内容的内存快照。编辑时的未锁定检查和锁定交付沿用各自规则。

## 四格式交付的成本

从 [RC2 七轮原始记录](../experiments/stage83legacy/rc2/runs/runs.json.gz)选择 `test`。按照[六条命令](../experiments/stage74/README.md)，每轮相加 SV、Verilog、两级 RTLIL、netmap 生成和完整核验的进程耗时。每轮先算占比，再取七轮中位数。核验包含检查四份实际文件。最后两列依次列初测和复跑下方命令的两个独立峰值。

| 工程 | 交付 P50 | 映射生成与核验合计占比 | 仅完整核验占比 | 生成 netmap 峰值 KiB | 核验峰值 KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| N4b 中断 | 4.013 s | 94.53% | 58.14% | 769,568 / 769,944 | 1,355,892 / 1,356,396 |
| R6c 竞争 | 1.282 s | 93.44% | 57.28% | 252,888 / 252,692 | 430,624 / 431,348 |
| R8 交接 | 1.513 s | 93.26% | 57.22% | 290,920 / 291,956 | 495,292 / 495,512 |

N4b 的 netmap 是 99,050,194 字节，单次核验约 1.29 GiB。原[双窗报告](stage-83rcperf.md)的 42,020 KiB 对应 N4b **双 RTL**。上述占比只描述这套四格式流程，不能当作纯解析占比、日常编辑成本或可省下的比例。两次同版峰值用于定位容量风险，未作跨版提速或回退判断。

首试从源码目录内导出，N4b 门级文件摘要与旧归档不同。用同一程序分别从源码目录和夹具外层目录导出，后者在 `\src` 中多了 351,384 处 `systems-12345678/n4b/` 前缀。仅在调查副本中去掉此前缀，两份文件逐字节相同。正式核验保留路径，沿用[原夹具](../experiments/stage74/__init__.py)的目录布局，校验输入身份、产物长度和本轮实体文件。临时目录名会进入来源信息，未断言不同目录间的摘要一致。

独立峰值可在仓库根用 Python 3.14、GNU time 和[解包程序](stage-83.md)复测。

```sh
python3 -m experiments.stage83 --check
python3 - target/p83build/one/dist/kit/xdl <<'PY'
import gzip, json, sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from experiments.stage74 import fixtures, digest, run

archive = json.loads(gzip.decompress(Path("experiments/stage83legacy/rc2/runs/runs.json.gz").read_bytes()))
xdl = Path(sys.argv[1]).resolve()
assert digest(xdl) == archive["tools"]["test"]["compiler"]
formats = ["gates", "rtlil", "sv", "v"]
with TemporaryDirectory(dir="/tmp") as temp:
    root = Path(temp)
    for name, _, args, meta, *_ in fixtures(root, xdl):
        if name not in ("n4b", "r6c", "r8"):
            continue
        case = archive["cases"][name]
        assert meta == case["input"]
        rows = [s["values"] for s in case["samples"] if s["label"] == "test"]
        assert len(rows) == 7
        totals = [sum(r[k + "_ns"] for k in [*formats, "netmap", "four"]) for r in rows]
        both = [(r["netmap_ns"] + r["four_ns"]) / t for r, t in zip(rows, totals)]
        check = [r["four_ns"] / t for r, t in zip(rows, totals)]
        for kind in [*formats, "netmap"]:
            (root / kind).unlink(missing_ok=True)
            out, err, _, peak = run([xdl, *args, "--emit", kind, "-o", kind], root)
            assert not out and not err
            assert (root / kind).stat().st_size == case["files"][kind]["bytes"]
        opts = [arg for k in formats for arg in ("--verify-" + k, k)]
        out, err, _, rss = run([xdl, *args, "--verify-map", "netmap", *opts], root)
        reply = json.loads(out)
        assert not err and reply["ok"] and reply["verified"] == ["map", *formats]
        print(name, median(totals) / 1e9, median(both), median(check), peak, rss)
PY
```

## 建议的执行顺序

| 执行窗口 | 工作与交付 | 如何决定下一步 |
| --- | --- | --- |
| 先做 90、86 的共同准备 | 固定上述 F51 对照，补齐逐包解析一致性。用 R6c、N4b 和一个独立多包工程做改叶、改接口、改依赖、报错和撤销。另封存一个未参与调优的工程 | 对照 CLI、编辑器、常驻与干净构建的来源、首错、行为和产物。分测进程启动、依赖解析、重建范围、首次正确结果 P50/P95 与峰值。先保证选对库再复用 |
| 同时开始 87 的定向诊断 | [计数器](stage-83legacy.md#两项追加诊断)为隐式步进，24,578 行完整请求两窗配对慢 2.38% 和 3.87%。拆解读入、解码、计划、执行、编码和传输 | 用相同轨迹、响应和首错验证原因。若多工程重现同一热点，提到下一项之前。显式事件和 ORC 单独立项 |
| 首个重点性能改动放在 88 | 先分析[完整核验中两棵值树](stage-83map.md)各自的存活与内存，再比较减少同时驻留和重复构造的方案。双 RTL 单列 | 同路径逐字节核对，保留合法重排、过期映射、重复键、超深输入、实体文件不符和原首错。按原双窗合同核对 CPU、墙钟、尾部和独立峰值，未证实收益时保留默认实现 |
| 按实测再分配 86、87、90 | 启动或解析主导先改编辑器调用方式。依赖重建主导先缩小失效范围，再分别试并行和持久缓存。执行主导再测短流水、频变输入和 JIT 建模成本 | 从编辑到首次正确结果验收。用保留工程复核，覆盖同时沿、停钟、复位、未知位、错误恢复和跨运行一致性。默认单程序不增加 LLVM 依赖 |

各组可同时准备，正式性能计时分开运行。大型工程按新压力取样，优先补真实异构层次、长时数据流和上游集成。先固定独立判据、首稿与变更，再做完整系统回归，保留未参与优化的工程用于最后检验。

## 持续推进的事项

- **标准库单独排期。** [45 项中 3 项有局部兼容承诺](../experiments/stage83build/LIBRARIES.md)。接续[第 80 阶段](stage-80.md)，按[预选判据](stage-78lib.md)分别评估 XMux、XOneHotDecode 和常用位宽，核对无效编码、未知位、面积、独立改宽与旧锁。流控和掩码保留各自的时序和成本判据。达到证据要求再扩大承诺。
- **85 从第一轮就收反馈。** [F17](stage-85names.md)两组首次都修对，[F53](language-feedback.md#f53-同步清空与接口即时屏蔽)已有显式写法。出现跨用途共性缺口才进入[四轮验证](circuit-validation.md#四轮验证与收录条件)，同时比较工具和普通库方案。真人评审继续暂停。
- **89 保留已有验证。** 每次改相关路径都跑已有数字模型与反例。新增 HX1K 保持、跨域和 I/O、UP5K DSP 内部路径、ECP5 硬 RAM 依赖[匹配模型](stage-68models.md)，通过显式目标包接入。实板不作前置，未覆盖的物理检查单列。
- **84 单独决定发行。** 项目许可、分发范围、正式修订和发布决定明确后，按[正式版条件](stage-84.md#正式版仍需决定的事项)独立重建并签收必测项。85～90 无需全部完成。正式版若纳入新改动，按实际交付物复验。外部包管理器、形式验证、CIRCT 和新平台各自按[已有条件](roadmap.md#大型工程与生态)推进。

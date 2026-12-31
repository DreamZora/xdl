# 82　带停顿与同址修补的配置表

[初作](../experiments/stage82patch/initial/)修复两次后通过，[首次修改](../experiments/stage82patch/modified/)一次通过。三条轨迹分别核对显式解释器、双 RTL 和两级 RTLIL，四种硬件输出各验综合前后。修改版保持每拍一次查询的吞吐与应答时序，增加了 1 位状态。额外的组合逻辑比状态变化更显著。

## 独立交付与发现

先封存[需求](../experiments/stage82patch/TASK.md)、[判据](../experiments/stage82patch/README.md)和[预期](../experiments/stage82patch/expected.json)，按原题验收后再给同一独立 AI 作者[变更单](../experiments/stage82patch/MODIFY.md)。验收未改作者文件，注错都在临时副本。未涉及真人评审。

| 修订 | 结果 |
| --- | --- |
| `75931dd7` 初稿 | `PatchTop.xum:16:49` 报 `E_NAME`，使用了保留字 `accept` |
| `5b050c29` 改名 | 改为 `rd_fire` 后，`PatchFlow.xum:12:22` 报 `E_RESET`，声明为域复位的信号又用于输出屏蔽。诊断经 `PatchTop.flow` 定位到顶层第 9 行的实例 |
| `d777b9ee` 第二次修复 | 声明 `reset none`，用普通输入 `rst` 实现即时输出屏蔽及同步清空有效位。三文件共 70 行 |
| `832d8618` 首次修改 | 同址时可选择转发掩码合并后的值，将选择结果和应答一起锁存。三文件增 26 行、删 10 行，共 86 行 |

两次拒绝已在历史文件上复现。任务要求复位期间接口立即显示零，域复位和普通数据有不同的合法用途。用显式逻辑处理后，解释器需走 [`--events`](storage.md#rust-存储与镜像)。两版 `--sim` 均因缺少声明的同步复位返回 `E_TARGET`，没有隐式首拍样本。历史 ORC 单独因存储返回 `E_TARGET`。两项都只验证拒绝。这个案例适合在诊断和文档中解释复位屏蔽及仿真入口的关系，单次交付不足以改变复位语义。

## 结果与代价

[实测归档](../experiments/stage82patch/check/results.json)记录编译器 `f80900b2`、历史 ORC `a9244e8b`、工具与输入的完整 SHA-256。原版、修改版、修改版固定 `rd_post=0` 各 701 拍，各 2,103 个观察点。每拍先在低电平改变输入，稳定后采沿前，再查上升沿后和保持输入不变的下降沿后。所有可见输出位都必须已知。上电先完整写入六个字，后续复位保留数组，未对未初始化内容作假设。

每条轨迹均接受 324 笔、交付 320 笔、复位取消 4 笔，满槽换入 287 次。另有 3 笔受阻请求被复位撤回，未计入接受数。修改版正常轨迹旁路 30 次，其中 8 次掩码命中但数值相同。选择位关闭后旁路始终为零，其他输出逐点回到初始合同。

| 结构或成本 | 初作修复后 | 首次修改 |
| --- | ---: | ---: |
| RAM 与读端 | 6 × 12，`read_old` | 6 × 12，`read_now` |
| 存储以外的状态 | 12 位同步读结果 + 5 位流控 | 12 位显式快照 + 6 位流控 |
| 各路径综合后触发器位数 | 89 | 90 |
| SV、Verilog、字级 RTLIL 各自的组合单元 | 190 | 285 |
| 门级 RTLIL 的组合单元 | 201 | 283 |

修改版把合并与旁路选择放在快照寄存器前，组合读没有引入额外的应答拍。双 RTL 经 Yosys 收集存储后及字级 RTLIL 中各有一个独立的单读单写存储，写时钟为上升沿，初值 72 位未知。门级直出展开六个字。各路都另从未优化副本执行 `synth -flatten -noabc`，检查无组合环、锁存和残余存储单元，扣除 `$scopeinfo` 后统计通用单元。另核对顶层端口、子实例、读写使能及掩码的来源、双 RTL 位置、字门网表位置和四种输出文件。该统计不代表特定器件的块 RAM、面积或频率。

归档的 `observations` 是各次新进程单独导出和事件回放的耗时及峰值 RSS。含启动、GNU time 包装和输出传输，不据此比较版本性能。

## 故障与恢复

[源级注错](../experiments/stage82patch/check/faults.py)在初作和修改版分别植入 6、9 个能编译的故障。表中拍号从 1 开始。所有故障都在指定观察点命中，解释器和硬件八条路径也逐位符合对应的独立故障模型。

| 失效行为 | 首差 |
| --- | --- |
| 无条件同址读新 | 第 8 拍沿后，数据 2105 变成 2265 |
| 忽略掩码 | 第 9 拍沿后，原版数据 2265 变成 1488，修改版 2520 变成 2344 |
| 丢失满槽换入 | 第 9 拍沿后，`rsp_valid` 从 1 变成 0 |
| 写入受下游背压 | 第 10 拍沿前，`wr_ready` 从 1 变成 0 |
| 非法地址映射到有效行 | 第 31 拍沿后，数据 0 变成 2643 |
| 复位期间整字写穿透 | 第 37 拍沿后，数据 2643 变成 4095 |
| 修改版忽略选择、整字转发 | 第 9 拍沿后，数据 2520 分别变为 2265、2344 |
| 修改版零掩码也报旁路 | 第 30 拍沿后，`rsp_bypass` 从 0 变成 1 |

修改版的忽略掩码与整字转发有相同首差，必须继续查后续轨迹。初调验收脚本时，只在复位时放开写使能的变体虽命中第 37 拍，至第 214 拍却偏离故障参考，因为该参考指定整字写。已修正注错副本，使其与封存的故障定义一致。复位清表、响应重采，以及修改版按值变化误判旁路只在模型中注入。

另在两版分别把应答口从 12 位改为 11 位，新进程与常驻进程的 `E_TYPE` 位置、消息一致。每版在同一个 V1 会话中交替装入故障和原文件。15 次行为故障及 2 次编译拒绝切回后，全部事件和 IR、双映射、四种硬件产物均与干净构建一致。

## 从仓库根复测

需 Python 3.11+、Linux、GNU time、Icarus、Yosys 和两份指定程序。测量机使用本地的 `target/p38/env.sh` 设置工具路径，仓库不分发该文件。复测时先把工具加入 PATH。输出目录须为新目录。

```sh
python3 -m unittest discover -s experiments/stage82patch -t .
exe=target/release/xumi
jit=target/deliver/rc/jit/release/xdl
work=$(mktemp -d)
python3 -m experiments.stage82patch.check --compiler "$exe" --orc "$jit" \
    --phase initial --out "$work/initial"
python3 -m experiments.stage82patch.check --compiler "$exe" --orc "$jit" \
    --faults --compare --out "$work/full"
```

单独检查初作不读取修改版文件。完整比较只剔除两份 Xumi 程序身份、进程耗时和峰值 RSS，各程序的实际摘要仍须在新报告中单独核对。离线测试从独立预期复算显式已知位事件、硬件文本和故障输出的摘要，不调用编译器。

复现作者遇到的两次拒绝需完整 Git 历史。沿用上面的 `work` 和 `exe`，从仓库根另执行以下命令。

```sh
bin=$(realpath "$exe")
for rev in 75931dd7 5b050c29; do
    mkdir "$work/$rev"
    for name in PatchTop PatchBank PatchFlow; do
        git show "$rev:experiments/stage82patch/initial/$name.xdl" > "$work/$rev/$name.xdl"
    done
    status=0
    (cd "$work/$rev" && "$bin" PatchTop.xdl --lib PatchBank.xdl --lib PatchFlow.xdl --emit ir) \
        > "$work/$rev/out" 2> "$work/$rev/err" || status=$?
    test "$status" -eq 1 && test ! -s "$work/$rev/out" || exit 1
    case "$rev" in
        75931dd7) expected='PatchTop.xdl:16:49: E_NAME:' ;;
        5b050c29) expected='PatchFlow.xdl:12:22: E_RESET:' ;;
    esac
    grep -F "$expected" "$work/$rev/err" || exit 1
done
```

# 60　HX1K 的逐位掩码写与实际网表回放

[RAM 扩展包](../extensions/ice40/ram/package.toml)验证了 4,096 个初始化位，在三份交换引脚的网表上仍会通过这项检查。用独立数组逐事件对照后，三份均暴露了错误。交换掩码或写地址时，11 项指定的时钟和读端口接线检查也全部通过。三类证据各有范围，读回检查不能省略。

## 怎样核对

1. 按[事前判据](../experiments/stage60ram/README.md) `310b464b`，使用 [256×16 转发 RAM](../experiments/stage39b/Manual.xum) 和完整的非零混合镜像。`xumi` 为显式包制锁。先运行 `ice40.ram:map`，核对与 [52m](stage-52mapping.md) 相同的映射产物、一个 SB_RAM40_4K 和实际单元清单。这次尚未回放，报告为 `functional_replay: not_run`。
2. [参考轨迹](../experiments/stage60ram/__init__.py) `31b8ab6b` 使用 [36a 的逐位数组](../experiments/stage36a/oracle.py)，同址读写时预期看到部分写入后的新字。每位写入后，取消写使能并再次读取同一地址。这样 4,096 次同址写都能区分短暂转发与实际存储落地。另有异址并发、零掩码、停读继续写、同步复位和复位后全地址读回。
3. 每拍依次给出稳定低电平、上升沿和下降沿，共 9,546 拍、28,638 个事件。首个低电平未给器件输出设预期，Xumi 此时的 `q` 和 `delayed` 都未知。余下 28,637 个事件各检查读口及一级延迟输出，共 32 位。Xumi 解释和实际器件映射分别对照同一份独立预期。
4. [交付试验](../experiments/stage60ram/__main__.py) `91efbf16` 从原始事件、合同和第一次映射的产物记录取得三份摘要。在第二次 `ice40.ram:map` 中加上 `--replay`、`--vectors`、`--model-root` 和 `--receipt`，另用 `--check` 重建。网表未变，完整回放报告与单独调用 `xumi_tools replay` 一致。故意把第 2 个事件的 `delayed` 预期改成 1，关闭凭据核对单独测试功能时，映射任务报错并拒绝交付。

## 首差与遗漏

[实测结果](../experiments/stage60ram/results.json)按从 1 开始的电平事件计数。每项互换只改变一个 RAM 物理端口的第 0 位和第 1 位。保留原凭据时三份副本均因摘要不符被拒。下表的故障行显式去掉凭据，再独立判断数字行为。11 处静态检查覆盖两个时钟脚、读时钟使能和八个读地址位，未覆盖写地址与掩码。

| 映射 | 接线偏差 | 不一致事件 | 第一次 `q` 错误 | 预期 → 实际，十六进制 |
| --- | ---: | ---: | ---: | --- |
| 原始 | 0 | 0 | 无 | 一致 |
| MASK 互换 | 0 | 13,068 | 785 | CA68 → CB68 |
| WADDR 互换 | 0 | 13,598 | 785 | CA68 → 4D68 |
| RADDR 互换 | 2 | 14,744 | 8 | F8C8 → 96FF |

第 260 拍停读，在地址 97 写入 `CAFE` 的高字节。第 261 拍恢复读取。第 262 拍执行零掩码同址操作，此时观察到前两种错误。读地址错接则在初始读地址 1 时就给出了地址 2 的内容。另用 [39b 的独立测试台](../experiments/stage39b/bench.sv)按沿前、沿后两点采样，将沿后状态保持到下降沿来计算预期差异次数。四份结果的首差和差异总数都与实际三次采样一致。

固定模型文件缺失、删掉末事件、漏掉下游输出、在采样沿同时变化读使能都由检查器拒绝。范围只含该配置的映射后数字行为。未验证器件首个低电平、其他 RAM 模式、布线、时序或实板。有关启动和时序可分别查阅 [52 冷启动](stage-52cold.md) 与 [52T](stage-52coverage.md)。

## 从仓库根复测

需要 Python 3.11+、Rust release、Yosys 0.52、Icarus 12.0 和固定的 iCE40 模型。仅运行可信的包、网表和模型。`XUMI_ICE_ROOT` 指定含模型文件的安装前缀。比较允许更换编译器可执行文件摘要，其他归档字段须一致。

```sh
python3 -m unittest discover -s experiments/stage60ram -t .
cargo build --release --locked --bin xumi
models="${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40"
work=$(mktemp -d)
out="$work/replay"
python3 -m experiments.stage60ram --model "$models/cells_sim.v" --out "$out" --compare
python3 -m xumi_tools replay "$out/contract.json" --netlist "$out/mapped/mapped.json" \
    --vectors "$out/events.jsonl" --model-root "$models" --receipt "$out/receipt.json"
```

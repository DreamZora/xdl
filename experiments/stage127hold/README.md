# 单座预约与过温继电器

从仓库根运行。只需含第 127 阶段能力的 `xumi` 和下面的两份输入文件：

```sh
d=experiments/stage127hold/seat
target/release/xumi "$d/reservations.xum" --verify --sim "$d/edge.jsonl"
```

第 2 拍接受 53；第 3、5 拍暂停；第 4 拍不能用 14 改写仍在等待的 53；第 6 拍恰好赶上第二个后继有效拍，第 7 拍暂停中撤销。把 [edge.jsonl](seat/edge.jsonl) 换成 [late.jsonl](seat/late.jsonl)，实际到场推迟到第 7 拍，`response` 应在第 6 拍就失败。还可用 `--emit verification` 代替 `--verify --sim 文件` 查看[预约器](seat/reservations.xum)的验证规则。

## 独立复测

[预登记](../through136/README.md)为 `8f665307`。2026-12-29 16:54:20 UTC 隔离[封存](spec.md)两题、起点、判据和故障。验证实现 `e68c114e` 于 17:02:37 UTC 冻结，收到独立保存的程序后才迁移预约器、派发继电器修改。`df57cab3` 公开输入和答卷。试验细节和结论见[保留报告](../../docs/stage-127-hold.md)。

开发端用 Python 3.11+、Icarus Verilog、vvp、Yosys、Bubblewrap 和 Linux 用户命名空间复测：

```sh
python3 -B -m experiments.stage127hold target/release/xumi > target/hold127.json
cmp experiments/stage127hold/results.json target/hold127.json
```

[独立预期](oracle.py)按物理座位重建沿前和沿后的引脚；继电器的报警行和首次到期失败行逐组预定。[验收](checks.py)检查两题的首差、误报、恢复和硬件输出。预约器的全部 `--verify` 在[隔离环境](../iteration/standalone.py)中执行，仅挂载程序、Linux x86-64 基础运行库和临时工程，激励从标准输入传入。继电器的[公开检查](edit/public.py)和两份[答卷](answers/)的计分在宿主端运行。

对两份正确电路复用[四格式回放](../constant_math/hold/hardware.py)，两种 RTL 单独解析后再加测试台，RTLIL 读回转为 Verilog，在通用综合前后对照独立引脚预期。记录使用 Python 3.14.4、Icarus Verilog 12.0、Yosys 0.52；更换综合工具后单元数可能变化。重复运行是回归，不增加独立样本。

# 串口监视器：从数据脚逆查完整支路

2027-01-02 UTC，起点 `51141853c`。冻结 [yadan_monitor.xum](../../../stage194/eg4/yadan_monitor.xum) 在 TD 上的 timing-23 真实接线。原导出程序 `4bfa49e7`，本次原生程序 [`b8f04b7f`](https://github.com/DreamZora/xumi/actions/runs/53313691404)。在[原始 54 份](../coverage.md)和[新增来源训练 108 份](../divider/README.md)中没有该种子。它属于原来 72 份复核及后续研究用过的工程，**不是盲测**。本次只用前 54 份校准得到的 1,042 个逻辑区位置和原有来源，不使用含该稿的 340 个扩展码或后续位表。先按校准和接线建立投影，冻结后在另一进程对照目标传输。不得据此传输拟合未知选源。

- 统计所有真实接收端，按实际接收脚而不是按网络名称区分时钟。保留寄存器出口、组合输出、外部与控制、常量在不同组的覆盖和缺口。只接受从实际驱动到物理接收脚同一网络的完整路径，复核逐点有向边、平行边、同码、借表、支路共享、配置地址和占用。共用段只计一次，不以完整分支代替整网。
- 建立普通数据网络的局部器件图，以网源及接收端的实际导体为观测边界，不代替外部焊盘或寄存器行为。一次原生交付应同时覆盖多根实际线路和分支，改动、断开必要选择及撤回均用同一编制包。原生生产只能挂载数据、引脚、独立投影电路和 Xumi，不挂 Python、工程树或目标镜像。
- 独立读取原生与 TD 实际 1,259 帧，核对全部已声明选择位的 0/1、逐分支根、每个输出实际绑定和已用路径。按[开关身份、直通占位、分叉撤回](../../../../docs/studies/pir-regressions.md)核查同码异源、错误分支、合法校验下错误选择和撤回。保留没有接通的首个缺口、旧结果和异常。未核对全芯片、时延或电气条件，不上板。只在已获准的主机离线检查，不公布厂商原件、位表、位置图或原始接线。

## 复跑与读回

同机 `ARCHIVE` 以[原始归档](../divider/README.md)为根，按原[时钟灯/串口组](../../tddata/boards.py)重放校准，串口目的稿固定为 `tddata/special-28e455b1/yadan_monitor/timing-23` 的接线、采集信息和独立传输。程序取 Actions 53313691404 的 Linux 包，放在 `eg4-53313691404`。原件和所有产物只保存在受控目录。需要 Python 3.11+、bubblewrap 和 Bash，输出目录不得已存在。

```bash
p="$ARCHIVE/tdcarry"
serial=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.serial --archive "$ARCHIVE")
"${serial[@]}" --out "$p/serial-prepare-2" prepare
"${serial[@]}" --out "$p/serial-native-1" produce --prepared "$p/serial-prepare-2"
"${serial[@]}" --out "$p/serial-verify-1" verify --production "$p/serial-native-1"
```

生产固定在核 3，核对时可以用核 6，不报告性能。第一步枚举所有非时钟接收脚，输出逐脚未决项、器件与两个观测用 Xumi 输入；每个输入端口对应一个实际物理出口，每个输出观察一个实际接收脚。第二步仅用原生程序编制器件和选路；`cut` 禁止共享干线下一个必经开关，`prune` 改为真的删除该接收脚。第三步独立复建地址、实际来源和借表内容，先读取两套字节，再查原生布局和逻辑网。删叶后只用原始 TD 帧检查保留的选择，另验原生差分与删除选择精确对应。初次装载训练入口缺少动作参数，校准进程启动前即停止，显式传入动作后按原范围执行。

## 扩展来源时把本次目标排除

第一轮 181 个未接通端点中有 111 个首先缺来源。沿用原来 108 份训练提案，按[原候选规则](../divider/learn.py)重新核对另 71 份，显式去掉串口 timing-23，禁止使用旧 72 份合并的来源码表。两组布局与早期 54 份有不同的种子与策略组合；按原有两处、两份复现和全组一致的门槛。原址范围、未知或不唯一即拒绝、逐位读回、共享支路撤回和全部端点分母保持。先冻结扩展、再检查每个原接法与新增或退回。不能把错误待测码补入或因为新增歧义降低门槛。

训练输入为原 `routing-train-1/data/candidate.json`，从[原训练流程](../divider/README.md#两批归档交叉检查与原生生成)的第一批获得。第二批只挂载另 71 份，不挂目标接线或镜像。保持首轮其余输入和故障：

```bash
"${serial[@]}" --out "$p/serial-review-1" review --candidate "$p/routing-train-1"
"${serial[@]}" --out "$p/serial-prepare-3" prepare --review "$p/serial-review-1"
"${serial[@]}" --out "$p/serial-native-2" produce --prepared "$p/serial-prepare-3"
"${serial[@]}" --out "$p/serial-verify-2" verify --production "$p/serial-native-2" --review "$p/serial-review-1"
```

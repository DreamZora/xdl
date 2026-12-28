# 86c　常驻编辑中的顶层检查与图生命周期

## 事先约定

本组用 [86b](../stage86phases/README.md) 的两套系统和原始任务回答四个问题。失效传播本身占多久，顶层组合依赖检查是否重复处理了已复用的子定义，发布快照是否实际销毁了仿真模型，重新展开时哪一步耗时最多。只插桩隔离的 RC2 副本，分段不代表任何复用方案的加速比。

- 每窗在同一逻辑 CPU 上跑 RC2 实包、同一实包的独立进程和诊断程序。按 86b 轮换三列顺序，互不共享源文件目录或进程。仅计常驻，保留首次预热但排除在分布外。之后每个进程连续 101 轮，每轮原顺序 11 步。两窗串行，所有慢轮次与失败原样保留。
- 每次与 [86a](../stage86edits/) 原始回复逐字节核对。检查硬件重建集合、重绑、计划复用、首错与沿前沿后值。计时外逐步对照常驻、新进程 V1 和 CLI 的来源、签名、双 RTL 及诊断。任一输出不符则停止。这里两套工程用显式文件清单，没有包锁。
- 从保存或提交到收到完整行、通过校验、CPU 与调度等待均保留原始纳秒数。子进程峰值为读取时的 VmHWM，常驻多步共享。保留原版与同版的逐轮绝对变化、探针对原版的逐轮有符号变化，各取中位数。端到端用原版。两窗、两套、三项有效修改分开看，逐次累加同组分段，再取 P50、最近秩 P95 和中位绝对偏差。
- 若复用子定义的摘要计算在两窗均为顶层连接检查的主要部分，优先试验按不可变定义复用该摘要，同时保留全量环检查与首错路径。若旧计划析构或仿真展开成本较高，应单列成因，不能由分段直接推断延迟释放或跨编辑沿用旧图的净收益。改动采纳需要另测实际版本的延迟及峰值。

## 计时边界

[构建脚本](build.py)以相同方式解出 RC2 和安装 86b 的时钟，在原 17 段基础上切出 15 段。时间数组及进入次数按 [PHASES](./__init__.py) 排列。每次从进程读完一行到 flush 返回恰好覆盖一次。预热和修复、检查、错误也要核对实际到达的分段。原组的对应关系如下。

| 原段 | 细分项 | 计入范围 |
| --- | --- | --- |
| index | propagate | 遍历旧定义，逐项比对来源、镜像和子定义依赖，构造未失效集合。从未建过图时跳过 |
| walk | top_finish | 进入顶层 Walk::finish 到 Builder::finish 返回，含查子定义、表达式和端口接线。其余解析、进入与子级处理仍留在 walk |
| walk | connections | top_scan 为前向引用检测、遍历、区分复用与重建、摘要入表。cached_cones 和 new_cones 各计每个子定义的依赖图和输出到输入的组合依赖摘要重算。top_graph 为顶层局部引脚图，top_cycle 为依赖排序、环检查与释放该局部图 |
| publish | release | 先克隆新快照，再量替换旧快照。retire 为其余快照和引用计数维护，drop_def 为真正销毁的旧定义字段，drop_plan 为其中旧仿真图及执行程序。后两段靠零大小字段的析构打点，沿用字段销毁顺序。drop_def 在计划析构后恢复，进入次数包含恢复，定义数按 retire 减一核对 |
| publish | drop_cones | 量本次构建产生的非空摘要表的释放。取出表后在替换旧快照后显式释放，可能比其余遍历临时量更早释放 |
| expand | expansion | limits 为宽度及展开上限，layouts 含初始模型、常量和读别名布局，inline 为逐实例发射、重定位、连接和寄存器收集，schedule 为扁平图排序、重编号与函数返回清理。剩余 expand 含计划查找和保存 |

原始 trace 依次为常驻 V1 就绪、收到请求、flush 打点、分段时长和进入次数。旧分段扣除新增项，其余含义同 86b。带探针列完整响应之后先收 stderr 打点再校验。调度可导致 flush 打点略晚于父进程取得完整回复，正差另列，不加到分段。计时包含探针与分类开销。

## 复测与复算

在仓库根运行。需要 Linux x86-64、Python 3.14、Rust 1.99、Git 历史中的 RC2 与已缓存的锁定 Cargo 依赖。仅构建命令在 `target/` 新目录提取冻结文件。实包、诊断程序和修改过的文件均核对摘要。两个窗口串行运行，每个 `--out` 指向新目录。可用 `--rounds 2` 作短测，离线 `--check` 只接受完整 101 轮。

```sh
python3 -m experiments.stage86detail.build target/p86detail/new
python3 -m experiments.stage86detail --compiler target/p83build/one/dist/kit/xdl \
  --probe target/p86detail/new --cpu 10 --out target/p86detail/a
python3 -m experiments.stage86detail --compiler target/p83build/one/dist/kit/xdl \
  --probe target/p86detail/new --cpu 12 --out target/p86detail/b
python3 -m experiments.stage86detail --check experiments/stage86detail/first
python3 -m experiments.stage86detail --check experiments/stage86detail/repeat
python3 -m unittest discover -s experiments/stage86detail -t .
```

每窗压缩原样本与摘要分开保留。`calls` 是与每份实测记录逐项核对过的次数。摘要的四个占比为同一次请求内的比值中位数。空分母记为 null。原版等待占比按系统、窗口、列在去掉预热后汇总 `wait_ns` 再除以汇总 `response_ns`。报告见[分段实测](../../docs/stage-86detail.md)。

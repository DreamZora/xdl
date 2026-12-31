# 开发版长短交错重放与首次请求

## 采集前登记

固定实际开发版静态程序 B，与 RC2 实包 A 和逐字节相同的独立重建 R 比较。记录[构建](../build.json)和完整程序摘要。原版 LLVM 只作功能对照。复用 [87f](../../stage87follow/README.md#采集前登记)和[原混合任务](../../stage87mixed/README.md#样本与判据)的输入、逐字节预期、首差与恢复。保留 [F60 的历史超线](../../../docs/stage-87f.md#首请求的尾部风险)，在实际长短交错中加入[等待标准输入的对照](../../../docs/stage-87g.md)。

- [F58 控制](../../stage87paired/controls.py)先做 96 步各两程序、常驻与冷建，共 384 份回复。另核对叶模块和镜像错锁、失败后原锁完整、修复与反向错锁，20 种参数传递和 7 次绑定缺失及恢复。用 0、64、1,024、8,192、32,768 个额外库键按 A/B/R、B/R/A、R/A/B 轮换。构建、原样重复、换键、清空、两行仿真分别比较 A、R、B 三轮最高累计 VmHWM，25 项逐项判定。再验 307 条计时外回复，含首差前缀、坏输入、批界、拒绝与显式重试。
- 确认控制通过、其他正式计时和仓库构建已结束、启动前一分钟负载低于 12。先 CPU 10 再 12，每窗 102 轮。每轮交替先做直发或先等标准输入，第二窗反向。**每种方式分别保留原完整顺序**，五组轮转，三程序六种顺序各 17 次。两种方式共 6,120 个独立进程。每进程七次请求，依次为无激励源码、首次两行建计划、长重放、两行复用、第 1,025 行首差、两行修复及再跑长重放。没有预热，不因系统干扰或观察到超线而筛选、截断或重跑。
- 两种方式都从写入前量到首字节和读完回复，每次另记子进程 CPU、调度等待和累计 VmHWM。首请求再从进程创建前量到首字节、完整回复，两项都在读取结束后的调度计数前截止。记录创建返回、是否观察到第一次 read(0) 以及写入前的间隔。直发不等就绪。等待方式在第一次写入前等到子进程进入标准输入的 read，含启动的两项均计入轮询成本，不能把两种方式的分位数相减推算启动成本。
- 两种方式各自复用 87f 完整判据。20 项长墙钟与 20 项长 CPU 均须逐轮 B/A − 1 的中位数小于 −median(|R/A − 1|)，且 B/R − 1 的中位数小于零。70 项墙钟 P95 和 70 项最高累计 VmHWM 分别逐项判断。两种方式另各有 10 项创建到首字节、10 项创建到首次完整回复的 P95。P95 一律取 102 次中第 97 个值，每项相对 A、R 较大者增加超过 5% 标为风险，大键峰值同线。任一风险、长项未确认或功能差异都不能报全组通过。不得跨方式、窗口、请求或组名合并样本。

## 从仓库根复核

离线用 Python 3.14 读取本目录的原始归档与 87f 对照。依次检查换库控制、两臂完整样本及负测。第二条重建独立预期，输出 `passed`，并按方式分别列出 `decision` 中的长短请求及峰值风险、`startup.risks` 中的含启动风险。时间除百分数外以 ns 为单位，累计高水位以 KiB 为单位。

```sh
python3 -m experiments.integration.replay.report --controls
python3 -m experiments.integration.replay.report
python3 -m unittest discover -s experiments/integration/replay -t .
```

重新采集需要 Linux x86-64、CPU 10 与 12，并能读取本进程所启动子进程的 `/proc/PID/syscall`、`schedstat` 和 `status`。只检查系统调用号和标准输入文件描述符，不保存地址。用 [RC2 实包和 LLVM](../../stage83build/README.md)、[两份独立源码构建](../build.py)生成如下四个程序，摘要须匹配。路径可替换。仓库归档只读，另建目录。

```sh
work=target/replay-repeat
mkdir "$work"
set -- "$work" --programs target/p83build/one/dist/kit/xumi \
    target/integration/A/target/x86_64-unknown-linux-gnu/release/xumi \
    target/integration/B/target/x86_64-unknown-linux-gnu/release/xumi \
    target/p83build/one/jit/release/xumi
python3 -m experiments.integration.replay "$@" --controls
python3 -m experiments.integration.replay.report "$work" --controls
```

确认控制和负载符合前述要求，再在同一环境连续跑两窗。采集前重新核对 307 条混合控制、源码和激励。回复字节比对及进程退出均在单次计时之外。

```sh
python3 -m experiments.integration.replay "$@" --time
python3 -m experiments.integration.replay.report "$work"
```

## 发布配置变更后的独立验证

`61333101` 修改发布构建选项。两版分目录归档，旧程序与原判仍保留。更换程序后从头复核控制和计时，采集前登记的输入、轮次、首请求两种发送方式及每项阈值全部沿用。以下离线入口选择新程序，去掉 `--production` 即复核原程序。`diagnose` 是事后分布核对，分别排序并给出实际第 97 位轮次，另给出逐轮配对变化和同版波动，均不改原判。

```sh
python3 -m experiments.integration.replay.report --production --controls
python3 -m experiments.integration.replay.report --production
python3 -m experiments.integration.replay.diagnose --production
```

重新采集时用同一 Rust 环境与 readelf 核对 [production.json](../production.json) 中的实际程序。重新构建见[统一入口](../README.md)。保留初版实包和 LLVM 对照，R 与 B 使用 `target/production` 中独立构建的两份程序。

```sh
work=target/production-replay-repeat
mkdir "$work"
set -- "$work" --production --programs target/p83build/one/dist/kit/xumi \
    target/production/A/target/x86_64-unknown-linux-gnu/release/xumi \
    target/production/B/target/x86_64-unknown-linux-gnu/release/xumi \
    target/p83build/one/jit/release/xumi
python3 -m experiments.integration.replay "$@" --controls
python3 -m experiments.integration.replay.report "$work" --production --controls
# 确认控制通过且符合采集前登记的窗口条件后执行
python3 -m experiments.integration.replay "$@" --time
python3 -m experiments.integration.replay.report "$work" --production
```

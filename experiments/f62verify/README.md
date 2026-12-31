# F62 正式版与修订版复测合同

[原始 1.0.0 计时](../release_perf/README.md)暴露了七处请求墙钟 P95 越线。[逐项数字](../../docs/1.0-performance.md#短请求的七处尾部风险)包括首次提交源码、提交两行输入以首次建立仿真计划、长请求后用两行输入复用计划。对应文件为 [1.0.0 原始样本](../release_perf/results/mixed.json.gz)。先重算旧版，保留其全部判断。修订版以同一开发版 `3aaec237` 的两个独立进程 A、R 为基线，不用不同时间运行的两个版本直接相除。

## 正式采集

只在其他构建、综合、测试和计时任务结束后开始，开测前一分钟负载低于 12。在 Linux x86-64 上显式指定开发版、发行包解出的静态程序 B、同修订 LLVM 版，另从独立构建记录取得 B 和 LLVM 程序 SHA-256。核对三份二进制、程序版本、静态与动态链接属性。采集前运行实际引擎控制组，包含 128 位的 ORC、129 位的拒绝及解释器重试。检查错误前正确前缀、首差位置与修复。LLVM 构建不参加计时。

1. 直接调用[原长短交错采集](../stage87mixed/README.md)，先 CPU 10，再 CPU 12。每窗 102 轮，每轮五个电路，A、R、B 每组各新开一个 V1 进程，六种程序次序各 17 次，电路轮转。每进程直接发送七条请求。依次是源码冷建、首次两行、长重放、复用两行、第 1,025 行首差、两行恢复、再次长重放。每条比较完整回复。另检查第 1,024 行首差、非法输入和溢出。两窗共 3,060 个进程、21,420 条请求。全部样本归档，不合并窗口、位置或剔除离群值。
2. 70 个位置分别核对墙钟 P95（第 97 项）和累计 VmHWM 最大值。以 A、R 各自对应统计量的较大值为基准，B **高于 105%** 标为风险。原七项逐一对照，新增、复现、未复现与峰值风险分别列出。原始纳秒与 KiB 保留精度后再判断。另列子进程 CPU 和调度等待供诊断。
3. 20 个长请求位置按两次重放、两个窗口独立分组。每组分别按墙钟和进程 CPU 测量。逐轮 B/A − 1 的中位数高于 median(|R/A − 1|)，且 B/R − 1 中位数大于零，按原 1.0.0 的镜像判据记变慢。沿用 87c 的提速判据，两者都未命中时方向未定。逐项保留风险，不能抵消。任何行为、覆盖、身份或测量顺序偏差直接报错。完整报告分别显示原七项结论、70 项风险、长请求变慢以及全部长项是否证实提速。没有发现回退不能等同于证实提速。
4. 任何补测必须保留首次样本。复核从二进制外部摘要、原始回复摘要、输入与时间样本重建，重新计算所有风险。带插桩的计时、部分轨迹和筛查数据不得替代正式报告。

## 候选筛查

仅在一颗逻辑 CPU 运行原顺序的前 12 轮，保留五电路与完整七条请求。每个请求位置每个程序只有 12 份数据，最近秩 P95 即最大值，易受干扰。评估时一起查看中位耗时和长请求方向。筛查用于决定后续修改或是否值得正式复测。它不具备第二窗口、全部 102 轮和 LLVM 对照，在文件格式及入口上与正式复核隔离。

## 仓库根复测

先用 Python 3.14 离线检查。首次执行命令只读原始归档，不调用编译器。原七项结果见[逐项分析](../../docs/f62-verification.md)。

```sh
python3 -m experiments.f62verify.report --released
python3 -m experiments.f62verify.initial
python3 -m unittest discover -s experiments/f62verify -t .
```

实跑使用 Linux x86-64，安装 `readelf` 与匹配的 LLVM 21 共享库。按[开发版构建说明](../integration/README.md)取得对照程序。以下 `static`、`llvm` 为同一修订的两个程序路径，`static_sha` 和 `llvm_sha` 来自独立构建记录。各采集命令须使用新目录。筛查可用未冻结静态程序。正式控制组和采集限 1.0.1。

```sh
base=target/production/B/target/x86_64-unknown-linux-gnu/release/xumi
python3 -m experiments.f62verify screen target/f62-screen "$base" "$static" --cpu 10
set -- "$base" "$static" "$llvm" --sha256 "$static_sha" --orc-sha256 "$llvm_sha"
python3 -m experiments.f62verify control target/f62-control "$@"
# 仅在独立窗口中执行下一条
python3 -m experiments.f62verify measure target/f62-full "$@"
python3 -m experiments.f62verify.report --run target/f62-full \
    --sha256 "$static_sha" --orc-sha256 "$llvm_sha" >target/f62-report.json
```

筛查输出的两列百分比分别为墙钟中位数与最大值相对各自较大基线的变化。正式采集会重跑控制组。正式复核中 `comparison.seven` 保存两个版本在各自窗口的原七项绝对值及变化。键 `base`、`repeat`、`fast` 分别是 A、R、B，名字不表示实测快慢。`delta` 为 B 减去 A、R 的较大值。`current.points` 中 `wall_p95_ns`、`peak_kib`、`cpu_p95_ns` 和 `wait_p95_ns` 覆盖每个位置。长项另查 `long` 下逐轮配对统计。`current.no_detected_regression` 要求无尾部、峰值风险且未检测到长项变慢。`current.all_long_faster_without_risk` 还要求所有长项均证实提速。工具异常、缺样本或身份不符直接报错。命令正常输出 JSON 只表示观察可核验，性能结论必须读取上述判定。

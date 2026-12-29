# 87g　首次请求里的进程启动余量

## 补测前登记

[87f 原始样本](../stage87follow/samples.json.gz)的 CPU 10 上，held 组第一次请求还没有激励，源码冷建墙钟 P95 超出 5% 线。Pipeline 的 pipe、event、held 三组在这一步的源码、请求和预期回复相同。此次只用这一份输入，分开计量新进程尚未开始读请求和已经等待标准输入的情况，保留原组判定。

- 沿用 87f 的 A、R 静态 RC2 及 B 静态 86f，每次创建新进程、不传预热请求、不重用工程。两个时点都用相同的 V1 请求，逐字节核对完整结果、命令退出和输入。原方式在启动返回后直接计量。另一方式等待 Linux x86-64 的子进程进入标准输入 read 再计量，未提交过任何字节。两者都记录包括启动的总时间和请求区间的墙钟、首字节、CPU、调度等待，等待方式另有轮询成本，不能用两臂相减推算启动的净成本。
- CPU 10、12 分窗串行，每窗 510 轮，两种方式逐轮交错，各方式三程序的六种次序分别执行 85 轮，共 6,120 个新进程。按原顺序值取 P95，逐项列出 B 相对 A、R 较大值的差异，超过 5% 标记。记录每窗起止与负载，程序和输入摘要前后固定，一分钟负载小于 12 且与其他正式计时及编译错开时启动。保留全部样本。
- 这项补测可判断相同请求下是否重复出现信号。两种方式都越线则继续定位实际编译与调度，只有直接发送越线则复查启动阶段。两种都未越线也不能替代长短交错任务，更不能据此撤回原来的停止记录。

## 复核和采集

```sh
python3 -m experiments.stage87startup
python3 -m unittest discover -s experiments/stage87startup -t .
python3 -m experiments.stage87startup --base target/p83build/one/dist/kit/xdl \
  --repeat target/p87d/bounded/original \
  --fast target/p86f/static/target/x86_64-unknown-linux-gnu/release/xdl \
  --out target/startup-check.json.gz
```

前两条无需二进制。第三条使用[87f 的程序](../stage87follow/README.md#从仓库根复核)，需要可读自己创建的子进程的 `/proc/PID/syscall` 和 `schedstat`。只查看 read 的系统调用号和标准输入文件描述符，不记录地址。父进程时间取单调时钟，单次请求区间从写入前至读取完整回复，含启动区间从创建前至读取请求结束后的调度计数。进程退出与字节核对不在上述区间内。

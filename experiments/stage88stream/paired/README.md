# 88b.2　两窗交错复测

[88b 首轮](../README.md)只测可行性，原判据、峰值与首错记录保持独立。本轮另行预登记一组完整双窗与独立峰值。保留 [88a 两组](../../../docs/stage-88a.md)的全部停止记录，不与本组拼接。使用同一批无插桩 Linux x86-64、Rust 1.99.0 默认 release 程序，基线 A 与 R 均为 `5634fb9161176bcf95a9c45fca8aa7fd021a7d867f8fd2afb54bed45ebe3527c`，B 为 `88f40d39d155adfb071918faa485e0de0e8089e195d64537a9656ed5f59d9e67`。采集时记录 B 构建源码的摘要 `f7f3758e7d8b91f28d2b88e64e3a9b1613fbef902a4ff40c92a7117e9b42ae35`。

## 计时前固定判据

完整复用 [83 的配对合同](../../stage83perf/README.md#预登记判据)与 [88a 的额外峰值和风险判据](../../stage88map/README.md#计时前固定判据)。只换入本批程序身份。若有超线或异常保留原组，不选窗、不自动重试、不改变默认。

- R6c 使用四格式，N4b 使用双 RTL。先检查实体摘要、核验、空白、截断、旧图、重复键与深度错误。任一不符即停。旧图只改选项，沿用 [88b 真实旧表](../README.md)的单独结果说明适用范围。
- 两窗分别在逻辑核 10、12 计时，监测核对调。普通用户，私有调度组，保留三段预检、每秒监测、同核线程与逐命令调度等待。不满足整机低干扰条件时按共享主机数据报告。
- 每窗每工程 12 组三元交错，冷交付、原图核验及重排核验须双窗墙钟与 CPU 同时达到原加速要求。对照 N4b 同样保留该要求。单列全部六项同版噪声超过 1.10、中位比超过 `max(1.05, 同版噪声)`、双窗重复尾部信号及独立峰值超过两基线最大值 110% 的风险。单窗尾部信号也保留。
- 独立进程在核 12 依 ABR、BRA、RAB 轮换，GNU time 取每份身份的最大峰值。R6c 原图核验须较两个基线中较低者至少下降 20%。超线或原合同未通过均停止推荐。此次不验发行包、可选引擎或硬件行为。

## 复测

按[88b 首轮构建](../README.md#从仓库根复测)取得 `work`，保留两份构建源码。使用满足 [82 固定核环境](../../stage82cpu/README.md)的普通 Linux 用户。从仓库根在同一 shell 运行，`paired` 目录须尚不存在。计时器在每个窗口自己限定 CPU 亲和性。不要在仅能访问逻辑核 2～5 的进程内启动配对测量。

```bash
python3 -m experiments.stage88stream.paired --base "$work/base/target/release/xdl" \
  --trial "$work/trial/target/release/xdl" --out "$work/paired"
python3 -m experiments.stage88stream.paired.review "$work/paired" --save
```

[入口](__main__.py)核对编译器、两套源码和二进制身份，在试验源码目录内调用 83 的配对采集。与 [88a 的时间补丁](../../stage88map/time.patch)一样，只替换预期基线摘要，替换限于当前 Python 进程的采集或复核调用。原始两窗与独立峰值由原驱动写出。[复核](review.py)运行 83 的完整报告校验，再按 88a 单独列出噪声和回退风险 `risks`、尾部信号 `tails`、原始停止项 `stop` 和环境判断 `quiet`。

从仓库根离线复核[本组记录](results/)时无需构建。

```sh
python3 -m experiments.stage88stream.paired.review
python3 -m unittest discover -s experiments/stage88stream/paired -t .
```

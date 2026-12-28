# 82　Linux 同核线程隔离下的完整交付

[非隔离四组](../stage82delivery/summary.json)已按原计划停止，未取得同组有效双窗。响应用户新增的隔离要求，独立测量以下条件，不替换、合并原始窗口。

- 使用 Linux [核心调度](https://docs.kernel.org/admin-guide/hw-vuln/core-scheduling.html)创建临时私有组。只作用于本次采集器及其后代。正式测量时编译器限制在预检选定的单一逻辑 CPU，监测线程固定到另一个物理核。每个计时子进程退出且停止计时后、回收前，要求实际继承私有组且亲和性仅含选定 CPU。按秒抽查负载，每五秒检查同核线程。共享缓存、内存、I/O 和抢占并未隔离。
- 用原 [79a](../stage79a/README.md) 的静态程序、输入、预热、负例、六种顺序各两次、墙钟边界和原环境门槛。仍因并发工具、缺采样、同核占用或负载超限等排除窗口。最多三组附加双窗，第一组两个窗口环境均合格立即停止，不按速度、噪声或方向删选。身份、输出和继承检查失败停止调查。每组开始前等待主机负载小于 4 且无并发构建。
- 沿用[配对区间、峰值及方向判据](../stage82delivery/README.md)，另按身份报告调度等待占总墙钟的比例。独立峰值另采一份。不得将隔离条件下的结论外推到主机全部任务、未隔离测量或其他版本。
## 从仓库根复测

使用 Linux x86-64 和启用 `CONFIG_SCHED_CORE` 的内核。普通用户执行，无需更改其他进程、全局超线程开关或调度器配置。新组仅由进程继承，调用进程退出后不再保留。预览版和原 RC1 路径按[历史程序](../stage79a/README.md)设置。

```sh
work=$(mktemp -d)
python3 -m experiments.stage82cores.memory --preview "$old" --candidate "$rc1" --cpu 12 >"$work/rss.json"
python3 -m experiments.stage82cores --preview "$old" --candidate "$rc1" --out "$work"
python3 -m experiments.stage82cores.report "$work/packed" --pack "$work"
```

第三次仍无合格双窗时，采集进程返回非零，仍须执行打包复核。实测独立内存组在首组预检被拒后、第二组开始前执行。计时排除规则不受影响。离线检查用 `python3 -m unittest experiments.stage82cores.test_cores` 和 `python3 -m experiments.stage82cores.report | cmp - experiments/stage82cores/summary.json`。

## 隔离边界

[记录](summary.json)的首组两个窗口预检发现即使最闲物理核，最高占用也有 16.80% 与 13.89%。第二组预检有外部工具。第三组两个计时窗口都完成了子进程回收前的亲和性和调度组核对，时间戳取在检查之前。计时分别在 CPU 9 与 10，监测线程在 CPU 0。两窗同核线程的峰值仍达 20.39% 和 13.36%。合计 720 次计时调用覆盖 12 轮 × 3 份程序 × 10 个命令 × 2 窗。操作系统仍可将不同组轮流调度至同一核心，N4b 单窗的编译器调度等待最高达累计墙钟的 10.62%。三组全部按规定排除。不能借用空闲时间片的结果推断整机独占。

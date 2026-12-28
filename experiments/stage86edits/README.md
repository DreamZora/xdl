# 86a　两套系统的连续编辑基线

以[复评](../../docs/roadmap-review-rc2.md)中的 R6c pipe/race 与 N4b irq 为样本，沿用[独立系统夹具](../stage74systems/README.md)和[连续编辑口径](../stage74edits/README.md)。只测 [RC2](../../docs/stage-83.md) 静态程序。完整轨迹与硬件验收沿用原报告，本轮只给编辑基线。两套系统均取从复位开始的前六拍，须覆盖各自第一条 LUI 提交，逐拍核对全部有效沿前和沿后输出。两套系统共用立即数模块和启动映像首字，不能当作两种独立的改写任务。

先在计时外用同样的工程对照新进程和常驻 V1 的源文件清单与摘要、签名和双 RTL，逐项与 CLI 生成的实际文件比较。正式测量每个系统各建一个连续会话，预先完整重放一次作为初始快照。101 轮每轮依次执行下表 11 步。每步都在单独目录以新进程和常驻两种模式交错执行，逐轮调换先后顺序。错误前后的文件在原路径改写。禁止跳过恢复或丢弃较慢的轮次。

| 请求 | 独立判据 | 常驻重建范围 |
| --- | --- | --- |
| check、sources、repeat | 不改设计。仅构建、仅附加来源图、仅回放六拍分开计量 | 均保留所有定义，回放复用计划 |
| leaf、leaf_back | 将 Imm32 的 U 型低位加 1，再改回。提交的 x8 应从 0x2000 变为 0x2001 | 立即数、处理器、顶层 |
| port、port_back | 导出 32 位提交指令的副本，再改回。各相位与 insn 相同 | 顶层 |
| image、image_back | CODE 第一字 0x2437 改成 0x3437，再改回。两处读返回、提交指令和 x8 都必须更新 | BootRom、顶层 |
| error、repair | 未声明信号须定位到 Imm32 和实际调用点。修复后恢复原轨迹 | 失败不进入缓存。修复复用最后成功的硬件与计划 |

计时从保存文件或提交请求开始，到读完一行回复，再到独立验证完成。新进程另记创建调用返回时间，调用返回后仍可能执行初始化。缓存命中下的 check 仍会执行文件 I/O、解析请求、依赖判定及回传，不能从中推出纯解析或纯编译时间。分开记录墙钟、保存、校验、进程 CPU 和内存读数。以 Linux 逻辑 CPU 亲和性固定测量，按中位数和最近秩 P95 汇总。比较不同进程寿命、观察应优先检查的代价，未设置跨版本提速试验。后续优化另测同版噪声和独立窗口。

## 从仓库根复测

使用 Linux、Python 3.14、原系统夹具和从 [RC2 归档](../../docs/stage-83.md)解出的静态程序。指定可用逻辑 CPU 和不存在的输出目录。离线复核需要生成输入，既不启动编译器，也不能代替实测。

```sh
python3 -m experiments.stage86edits --compiler target/p83build/one/dist/kit/xdl \
  --cpu 10 --out target/p86/new
python3 -m experiments.stage86edits --check target/p86/new
```

临时验证可加 `--rounds 2`，正式 `--check` 将拒绝不足 101 轮的记录。每次通过标准输出从 CLI 取得源图、签名、SV 和 Verilog，源图不带数据镜像参数。离线复核按产物摘要检查变化范围、故障一致性和切回，另从去重的完整会话回复复核激励预期与重建集合。

每轮保留 `/proc/<pid>/schedstat` 的该任务执行和调度等待差值，不含客户端，也不扣除墙钟中的等待。VmRSS 和 VmHWM 在收到回复后读取，常驻进程高水位跨请求累计，均未覆盖退出时刻。

[首窗](rc2/)使用逻辑 CPU 10，[复测](repeat/)使用逻辑 CPU 12。各自保留完整原始样本。进程身份及复用按请求验证，VmHWM 取最大观测，不能用相邻读数下降直接判定重启。

```sh
python3 -m experiments.stage86edits --check experiments/stage86edits/rc2
python3 -m experiments.stage86edits --check experiments/stage86edits/repeat
python3 -m unittest discover -s experiments/stage86edits -t .
```

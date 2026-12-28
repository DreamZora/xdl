# 88a　独立双窗补验与适用边界

首轮 [09888767](results/) 第一窗有六项同版噪声超线，保留原判。只追加一组完整复测。用同一普通 release 试验副本及两个无插桩程序，运行前后核对[原 SHA-256](README.md#计时前固定判据)。仅把结果目录改成全新的目录。原始样本和判定按组保留，不能摘取各组窗口拼接。沿用两个工程、全部命令、12 组三元配对、亲和性、三段预检、后台进程与同核监测、CPU、墙钟、尾部、错误、峰值和全部停止线。任一原判据未通过即不采用，不以补验成功抹去首组风险。

另用单定义的大容量同步 RAM 和真实 R6c 网表做边界复查。对正常与已过期的追踪表分别核对正确输出或完整首错、峰值和耗时。保留实际文件及多处同时损坏时的诊断优先级。该复查用于定位适用范围，不能替代上述任一组计时，不计入双窗口判据，不能据此推断稳定提速。

## 边界输入与测量约定

在额外的工作目录中安排两组观察。第一组用 [Ram](../../examples/storage/ram.xdl) 的 `W=32`、`D=1024`，只有一个定义。第二组沿用 R6c 的 pipe/race 配置和相同镜像。对每份源码在首行插入一个空行，生成带旧行号的真实网表映射，再切回原件。核对以下三种输入，每种按 AB、BA 各一次，在 GNU time 小启动器下记录核验四份实际文件的墙钟、CPU 及峰值。计时不含输入准备或生成。

- 当前完整映射必须通过。
- 旧映射须首先指出来源变化。
- 保留当前来源、选项及输出摘要，仅换入全部旧追踪表，必须指出 definitions 不符。旧表与新表数量、键与连接一致，变更至少一条实际单元或线的源码坐标。

其次截断门级实体文件，检查当前映射可报出实体差异，带旧表时映射错误仍优先，恢复后重新核验。另列环境监测和重复次数，不拿两对观察判定速度或归因。

## 复现

按[两份程序](README.md#从仓库根复测)的命令准备好同一 shell 中的 `work`、`base` 和 `trial`。使用原有目录时需保留试验副本中的时间脚本补丁。只在受信的 Linux x86-64 测试机上运行，建议先确认普通用户能单独使用 CPU 10 和 12。独立复测的每个新目录都须完整保存。

```sh
set -eu
test "$(sha256sum "$base" | cut -d' ' -f1)" = 5634fb9161176bcf95a9c45fca8aa7fd021a7d867f8fd2afb54bed45ebe3527c
test "$(sha256sum "$trial" | cut -d' ' -f1)" = 6f3fbf28a61fcdf9684bba06e92952f04e8db068599e534ddc65c7255ef227b6
repeat="$work/repeat"
mkdir "$repeat"
(cd "$work/trial" && python3 -m experiments.stage83perf --base "$base" --trial "$trial" --out "$repeat/results")
(cd "$work/trial" && python3 -m experiments.stage83perf.report "$repeat/results") > "$repeat/results/summary.json"
python3 -m experiments.stage88map.limits --base "$base" --trial "$trial" --out "$repeat/limits.json"
gzip -nc "$repeat/limits.json" > "$repeat/results/limits.json.gz"
```

额外边界试验使用逻辑核 12，核 10 监测每秒负载、编译工具和同核另一线程的分段忙碌度。CPU 时间包含独立 GNU time 启动器。每一轮校验原始回执及退出码。峰值取每身份两次运行的最大值，时间取两次中值。不使用该组比较判定版本提速。

从仓库根复核[封存的独立双窗与边界试验](repeat/)，同时核对原有首组完整记录、两组程序身份和不同实测输入窗口。

```sh
python3 -m experiments.stage88map.recheck
python3 -m unittest discover -s experiments/stage88map -t .
```

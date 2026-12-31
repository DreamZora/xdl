# 57　把 SG13G2 时序分析装入独立扩展包

**构建系统传入一个目录，`xumi` 校验并锁定内容。** 运行静态时序分析时，调用方再显式选择可信的外部任务。[ihp.sg13g2](../extensions/ihp/sg13g2/package.toml) 登记器件、寄存器、工具与分析程序。编译器和解释器不依赖工艺库，不自动执行包内代码。没有新增时钟语法。

## 两个任务

在仓库根构建 `cargo build --locked --release --bin xumi`。使用 Python 3.11+、Yosys 0.52、ABC 和 OpenSTA 2.0.17。先[准备三个固定版本的 Liberty 文件](../experiments/sta_probe/ihp/README.md#复现)，将目录设为环境变量 `XUMI_LIBERTY`。包只记录库的要求和摘要，不分发这些文件。

```sh
out=$(mktemp -d)
pkg=extensions/ihp/sg13g2
target/release/xumi --extension "$pkg" --emit extension-lock -o "$out/sg.lock"
set -- python3 -m xumi_tools extensions --extension "$pkg" --locked "$out/sg.lock"
"$@" --run ihp.sg13g2:timing -- examples/stage10/PipeAdd.xum \
  --timing examples/stage10/p10.xumt --timing examples/stage10/ports.xumt \
  --liberty "$XUMI_LIBERTY" --out "$out/add"
"$@" --run ihp.sg13g2:clockpaths -- examples/clocks/level.xum \
  --timing experiments/stage24/generated.xumt --relation experiments/stage24/generated.toml \
  --corner fast_1p32V_m40C --corner typ_1p20V_25C --corner slow_1p08V_125C \
  --liberty "$XUMI_LIBERTY" --out "$out/paths"
```

分别查看 `$out/add/report.json` 和 `$out/paths/report.json`。重验时将对应的 `--out DIR` 换成 `--verify-report DIR/report.json`。两条命令在上述输入都满足约束。前者每角检查 41 对起止点的 min 和 max。后者每角只查两级同步链的 4 项，整机保留 `full_design: not_run`。单钟默认查三角，双钟默认只查典型角。

- [单钟适配器](../extensions/ihp/sg13g2/engine/timing/__main__.py)接受显式源码或原工程清单。仅显式运行包任务且工程和命令均未指定目标时才使用包内的 [target.toml](../extensions/ihp/sg13g2/target.toml)。重复指定目标会报错。
- [双钟适配器](../extensions/ihp/sg13g2/engine/clockpaths/__main__.py)要求提供关系文件。更换器件或关系要重新分析。未决关系不能按异步切除。查得路径和明确豁免单独计数。
- 外层锁相对于调用工作目录，报告另含以包本身为基准的完整内容身份。保持相对布局整体搬移可沿用原锁。改变工作目录后重新制锁，改变源码路径写法后重建报告。验锁不提供执行沙箱。
- `ff86400c` 把实现移入包。[15](stage-15.md) 与 [24](stage-24.md) 的旧命令通过仓库内两个相对目录链接使用同一份代码。分发旧命令时要一并保留链接目标或实拷贝文件。新部署只需要通用工具和明确传入的包，首版包内 20 份登记文件均为普通文件。[第 61 阶段](stage-61.md)的 1.1.0 版新增双主钟工程任务，共 27 份登记文件，更新后须重新制锁。

## 同一条路径的数值为何可能看似矛盾

慢角二分频报告给出的到达时间是 10.242663 ns，要求时间是 29.796684 ns，裕量是 19.554024 ns。直接相减得到 19.554021 ns。旧工具允许的差值为 2 fs，因此误拒了这条路径。原因是 OpenSTA 2.0.17 分别以单精度换算和显示三个数值，相减发生在换算前。

`49f138dd` 和 `8ec2758a` 让两个任务在每条路径打印一次原始秒值。先按建立或保持方向检查单精度差值，涉及额外时钟偏移计算时也接受秒值相差不超过 2 fs。再[逐项重现换算与显示](../extensions/ihp/sg13g2/engine/timing/common.py)，检查符号及 MET、VIOLATED 判定。丢失或重复原始行、非有限值、改一个显示末位、两处一起伪造裕量或翻转结论都必须报错。仅 30c 的历史归档测试显式选用旧格式。新报告缺原始秒值直接失败。

| PipeAdd 周期 | 20 ns | 30 ns | 40 ns | 50 ns | 100 ns |
| --- | ---: | ---: | ---: | ---: | ---: |
| 每组三角实查 | 246 | 246 | 246 | 246 | 246 |
| 旧显示值算法会拒绝 | 7 | 0 | 27 | 29 | 67 |

[精度回归](../experiments/stage57precision/test_precision.py) `651eed2c` 核对以上 1,230 项和 11 种反例，最大显示差 7 fs。此组与[隔离验收](stage-57sta.md)分开计数。后者由 `91caa721`、`e0973d2a` 复核 768 项观测和 2 项豁免，保留 26 个真实负裕量和一组未决关系。外部程序成功退出仍要查漏测路径。

```sh
python3 -m unittest discover -s experiments/stage57precision -t .
python3 -m unittest discover -s experiments/stage57sta -t .
python3 -m experiments.stage57sta --compiler target/release/xumi --liberty "$XUMI_LIBERTY" --compare
```

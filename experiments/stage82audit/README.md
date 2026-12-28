# 82　同一程序复核事件行为和物理实现

在第 82 阶段[六份工程回归](../stage82/README.md)上追加 [HX1K 物理检查](../../docs/stage-82t1.md)、[三角映射](../../docs/stage-82t2.md)及 [SG13G2 布线反标](../../docs/stage-82t3.md)。需要三项各自固定的工具、模型与完整 Git 历史。执行器只接收显式指定的程序、Liberty 目录和本地工具包。OpenROAD 的获取与摘要核对见 [82t3](../stage82t3/README.md)。复测时主程序与 ORC 版本从同一可信的源码修订构建。编译器和工具不需要安装到系统。

从仓库根在 Linux x86-64 上运行，当前检出版本的生产源码应和待复验修订一致。旧版回放可改在相应修订的干净工作树中构建 ORC，并把程序绝对路径传给此处入口。采样期间不要执行下面的构建与 EDA 回归。

```sh
set -eu
work=$(mktemp -d)
python3 -m experiments.stage18 --revision af2c470b --out "$work/xdl.tar.gz"
tar -xzf "$work/xdl.tar.gz" -C "$work"
cargo build --locked --release --bin xdl --features llvm-orc --target-dir "$work/jit"
python3 -m experiments.stage82audit --compiler "$work/xdl" --orc "$work/jit/release/xdl" \
    --libs "$XDL_LIBERTY" --bundle "$bundle" --out "$work/replay"
python3 -m unittest discover -s experiments/stage82audit -t .
```

`summary.json` 核对交付程序、独立 ORC 程序、六份工程报告及三组时序观测。工具内部的 `--compare` 会逐项核对实际结果，分别允许替换编译器。外层入口须检查它们与同一份程序相符。工具包、设计、测量条件和通过范围见各项报告。离线测试只复核证据及错版反例。新版本须保留新的二进制摘要。

## 统计全图求值次数

下面的取数程序在两个一次性 Git 快照里开启 `profile-replay`，只增加一个读取已有计数器的方法和对其调用。沿用无插桩试验的四份输入和逐值校验，在中点与尾部注错，核对首差。统计一次 `settle_tracked` 对应的数据与未知掩码遍历，分母是整条轨迹。无论次数多寡都不从该版本取时间。重新构建时区分程序摘要和行为。

```sh
python3 -m experiments.stage82audit.counts --out "$work/counts" >"$work/counts.json"
```

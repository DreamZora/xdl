# 53c　UP5K 乘法器的独立 nextpnr 适配

[52T](../../docs/stage-52coverage.md) 的无路径结果保留。以 [nextpnr 0.9](https://github.com/YosysHQ/nextpnr/tree/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40) 和 [IceStorm](https://github.com/YosysHQ/icestorm/tree/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz) 为源，只在独立构建中增加 UP5K 扩展。先固定判据。

1. 对照本地器件库和 IceStorm 的原始模式参数，精确匹配符号、寄存器位置和输出选择。仅支持正沿、同符号、纯乘积。未知参数、其它器件、缺失所需弧和不支持的模式应中止。禁止以其它型号或固定常量补时序。
2. 按 IceStorm 的原始 A、B、O 引脚保留全部数据相关弧，包括额外物理弧。组合模式同 nextpnr 0.9 的 slow 列取上升下降最大值、截断为整数 ps，另查向上取整的影响。核查原始网表与补丁版的固定布线以及重新布线。逐引脚检查时序导出，验证完整数据路径和 50 MHz 判决。
3. 对照 16×16 BYPASS、8×8 BYPASS 和 16×16 注册模式，在 8 位有效输入上跑全部 65,536 对，另查符号及不支持配置。注册模式仅验证器件库里有证据的外部建立、保持和时钟到输出弧。不可见的内部寄存器路径和最低时钟周期单列，不能由边界频率推断。

## 复测

离线运行 `python3 -m unittest discover -s experiments/stage53db -t .`。完整核验需要 Python 3.11+、Git、CMake、Ninja、C++、Eigen3、Boost 和 [51 的 UP5K 工具环境](../../docs/stage-51timing.md)。实测 GCC 15、Eigen 3.4 和 Boost 1.90。补丁移除了 Boost 1.90 中已无需独立链接的 system 组件。使用本地依赖前缀时给 build 增加 `--prefix "$d/deps/usr"`。安装在标准搜索路径下可省略。

准备前述两个上游修订的本地 Git 工作树。构建只在新目录复制并修改 nextpnr。通过 `XUMI_ICE_ROOT` 指向已有的 iCE40 工具前缀，默认 `/usr`。覆盖工具会检查 5k 数据库、时序表和 Icarus 所用模型。实验读取可信输入并运行外部工具。

```bash
d=target/p53/db
python3 -m experiments.stage53db.build --nextpnr "$d/nextpnr" \
  --icestorm "$d/icestorm" --out "$d/rebuild" --jobs 10
python3 -m experiments.stage53db --icestorm "$d/icestorm" \
  --patched "$d/rebuild/build/nextpnr-ice40" \
  --compiler target/release/xumi --out "$d/check" --compare
```

输出目录须尚未创建。每个模式保留映射网表、回放程序、三套 ASC、SDF、实际布线、报告和日志。跨构建核验只允许编译器与补丁版可执行文件的二进制摘要变化，补丁、生成器、源数据及测量结果仍须匹配。参见[实测和覆盖边界](../../docs/stage-53db.md)。

# 53c　UP5K 乘法器的独立 nextpnr 适配

[52T](../../docs/stage-52coverage.md) 的无路径结果保留。以 [nextpnr 0.9](https://github.com/YosysHQ/nextpnr/tree/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40) 和 [IceStorm](https://github.com/YosysHQ/icestorm/tree/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz) 为源，只在独立构建中增加 UP5K 扩展。先固定判据。

1. 对照本地器件库和 IceStorm 的原始模式参数，精确匹配符号、寄存器位置和输出选择。仅支持正沿、同符号、纯乘积。未知参数、其它器件、缺失所需弧和不支持的模式应中止。禁止以其它型号或固定常量补时序。
2. 按 IceStorm 的原始 A、B、O 引脚保留全部数据相关弧，包括额外物理弧。组合模式同 nextpnr 0.9 的 slow 列取上升下降最大值、截断为整数 ps，另查向上取整的影响。核查原始网表与补丁版的固定布线以及重新布线。逐引脚检查时序导出，验证完整数据路径和 50 MHz 判决。
3. 对照 16×16 BYPASS、8×8 BYPASS 和 16×16 注册模式，在 8 位有效输入上跑全部 65,536 对，另查符号及不支持配置。注册模式仅验证器件库里有证据的外部建立、保持和时钟到输出弧。不可见的内部寄存器路径和最低时钟周期单列，不能由边界频率推断。

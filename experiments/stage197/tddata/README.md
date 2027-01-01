# 借助 TD 自带的材料定位 EG4 物理数据

起点 `1be9b520`。在获准的本机断网目录进行。用 `TD_Release_2026.2_SP1_NL` 安装根内的 `arch/device_resource/device_resource.csv`、`arch/eagle_macro.v`、`doc/cmd/help_comment_phy.json` 和 SWUG105/116/117，核对普通接口；安装数据库仅辨认容器和可读记录，不绕过受保护内容。只在 TD 正常运行时以只读方式挂入已配置的授权目录。原工程、日志、物理表与输出不公开。

- **型号对照。** 只接受 EG4S20NG88。资源表与[公开资料](../../../docs/studies/fabric-eg4-yadan.md)的 19,600 物理 LUT 和 FF、4 PLL 交叉核对，不能把相同芯片的大封装或同引脚数的 EG4A20NG88 当作目标。宏声明默认值不能代替真实口极性或受保护的仿真模型。
- **命令是否可用。** 安装内命令说明不一定等于本版本批处理入口。先在正常导入器件的进程中对应核对当前可见的 `query_current_package`、`query_current_arch`、`report_route_status`、`report_routing_resource`、`routing_resource_check`、`write_pnl`。只有可用时才调用报告。没有正常执行入口时报告缺项，不调用私有符号或更改权限。
- **复核身份。** [原 LUT4 自有对照](../tdtruth/README.md)的 `0962` 和 `0D62` 相差第 10 行。复跑保持 P2…5 输入、P10 输出、种子 1 和 32 个开关计数。若能得到真实的线路序列，两稿要逐项对照来源、去向与连接；只计数、只给网名或路径延时仍不够。去掉或交换一路要检出；恢复后结果应重现。若有可核实的资源图，将选路交叉对照独立图，而不是根据路由成功补画边。
- [上游风险](../../../docs/studies/pir-regressions.md)：同端点同极性仍可有多只开关。资源图、实际使用的线路、对应配置位和可授权的完整数据分别判断。普通报告或可导出的工程并不自动赋予公开分发器件数据库的权限。

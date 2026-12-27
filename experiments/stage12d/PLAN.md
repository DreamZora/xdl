# 12d 接口与布局预登记

基线为 `f3d6050` 的 Rust XDL，冻结的 release SHA-256 为
`86616c44124b1c0c820d260913182ef73a1aecfe1633dbf60ae38d7e0201af2f`。
F01、F02、F08 先做独立工具。合同手写且独立维护，禁止从设计、映射或生成器导出期望。
检查当前编译的 IR 和双 RTL 映射，保留实际连接、形式端口和信号声明的位置。
布局生成普通组合 XDL。工具不修改 `next`，不推断硬件协议或软件访问策略。

1. [视频](video.json)按 7×5 输入的 3×3 光栅窗口与 5×3 输出定义。窗口低字节为西北，
   中心不参与梯度。输出按强度、横坐标、纵坐标、帧尾从低到高排列。两个子实例全端口覆盖。
   去掉 valid 输入、误接到输出应由编译器拒绝。互换同宽坐标、错取窗口相邻字节、
   将下游 ready 换成同宽信号应在编译成功后被工具拒绝。另故意改梯度，要求明确记录合同漏检，
   用视频独立全帧参考检出。
2. [R4c full](mcu.json)按轮询固件固定 IO 页 0x1000，GPIO 为槽 1，看门狗为槽 6，
   本地地址保留低四位，偏移 4 喂狗、12 写一清零。在到期且清零的同一拍保留到期。
   看门狗全端口覆盖，桥和 GPIO 仅查所列字段。把掩码改为 7，替换片选，互换两路同宽返回，
   篡改字节使能或反转清除优先级均需定位。用已审查的轮询机器码和独立看门狗轨迹，
   分别验证非零偏移与同拍竞争，记录第一个行为差异。
3. 生成 Pixel、Patch、Address、Data 的拼接、拆分和位掩码，独立逐位单热点检验两个方向，
   避免错误排列互为逆运算。重叠、越界、零宽、空洞、重复名、顺序不符、缺字段合同必须失败。
   不把结构比较当作等价证明或全工程覆盖，不新增核心语义。原写法和错例都是公开回归。

计划从仓库根运行 `python3 -m unittest discover -s experiments/stage12d -t .`、
`python3 -m experiments.stage12d --compiler target/release/xdl`。
复查 `python3 -m experiments.video --quick --compiler target/release/xdl` 与
`python3 -m unittest discover -s experiments/mcu -t .`。单独注明未执行路径。

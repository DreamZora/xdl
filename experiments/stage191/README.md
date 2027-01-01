# 191 · 成组写入与配置帧预登记

基线 `31237d12`，与 `f2976c1e` 的旧协议及[帧测试](../../tests/fabric_encode.rs)对照。
公开输入沿用[两输入设计与引脚](../stage184/description/examples)，只换[器件描述](device.toml)。
旧声明不接受 `groups`、`bank`。此例是用公开规则构造的协议测试，不是可烧写的器件包。

## 先验与故障

- [X-Ray c9f02d85 组补写](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/fasm2frames.py#L171-L250)包括未用站点。
  引脚 1 触发 A：空脚 5 对地址 7 清零、8 置一，B 组空脚 6 的 9 保持初值 1。
  输入 a 换到 4，改由 B 清除 9，7 保持 1，8 保持 0。两次地址 3219 均置一。
  XOR 的四行与三条开关占地址 0～6，按地址从低位排为 `76`；
  合并后为 `376 → 0f6 → 376`，改 AND 为 `378`。对每个函数穷举输入。
  同一触发者追加相反写入须报两处来源和位号，未用站点拼错也须拒绝。
- [X-Ray #2574](https://github.com/f4pga/prjxray/issues/2574)报告不存在的站点经别名落在其他位置；
  [#2573](https://github.com/f4pga/prjxray/issues/2573)报告错料号多发帧却成功。
  [openXC7 #27](https://github.com/openXC7/prjxray/pull/27)已合入，回归覆盖不存在的列内地址和行。
  本例不导入第二份帧文件或有符号别名；校验所有组员、地址重复、末位越界和源覆盖，
  并以固定地址序列检出仍在合法范围内的错址。数据表本身的真伪须另查器件依据。
- [101 字与帧内纠错](../../docs/studies/fabric-formats.md#从配置特征到真实镜像还差什么)：
  每帧 3,219 个配置位，字 50 低 13 位留给 ECC。首帧只有字 0 为 1，ECC 必为
  `0320`；同区第二帧全零且不得省略，跨区后第三帧含设计。区末和流末各补两帧零。
  每条实际记录的头为区号一字节、小端双字节地址、大端双字节字数。
  两字节同步字 + 三个头 + 七帧 × 404 字节 + 两字节连续校验，共 **2,847 字节**。
  取出落盘镜像，分别删掉一帧填充、修改地址、污染第二帧、翻转 ECC、损坏流校验；
  结构和内容故障即使重写流校验也必须被独立读回拒绝。恢复后逐字节相同。
- [OpenFPGA 省零条件与 FASM 零语义](../../docs/studies/pir-regressions.md)：
  schema 2 指向配置源的条件帧或裁零需给出硬件复位到零的依据；CRC 重置不算。
  schema 1 按原字段与旧包约定读取。错长度、错误覆盖、相反写入、无复位依据不得发布半包。
- 对照[两种旧协议](../fabric/encoding.md)，增加非对齐来源与首错优先级反例。
  复用[四包探针与计时入口](../stage186/benchmark/README.md)，同一布局和实际数据比较复查、
  编码至完整落盘和全程；两窗、同版副本、轮换次序并逐字节复核。
  只测内存 CRC 或仅测本夹具不判提速。生产与独立解码分开，实板不在本例范围。

## 复跑

在 GitHub Actions 用当前构建执行 `cargo test --locked --test fabric_frames --test fabric_encode --test fabric_configuration --test fabric_description --test implement`。
普通版和静态 ORC 版再分别在宿主调用隔离读取器；具体命令见[阶段说明](../../docs/stage-191.md)。

在 Linux Actions 宿主运行 `python3 -B -m experiments.stage191 "$xumi"`，需要 Python 3.11+、bubblewrap 和 ldd。
[带时序设计](timed.xum)给原逻辑加参考钟和输入输出约束，[引脚表](pins.json)增加第 7 脚；
用同一组位预期检查九档、改逻辑、换脚和撤回。失败不应留下输出目录，恢复复用失败路径。
两族实际协议按[固定成本入口](../stage186/benchmark/README.md)再核对 `pack_write_ns` 和 `configure_write_ns`。

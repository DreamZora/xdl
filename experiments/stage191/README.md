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

## 追加判据：外部块长、帧内校验和文件头

基线 `fd033a5d`。现有 `length` 只表示负载字节数，无法把整个块的位长放到局部校验之外。不能为每种协议改一次编译器，也不能让脚本替用户补齐关键字段。以下用独立数字夹具验证新声明，不涉及真实器件的物理位址或烧写。

[Project Tang 主线读取器](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Bitstream.cpp#L506-L534)在首帧带入前块的校验状态，后续逐帧清零。已合入的 [#3](https://github.com/mmicko/prjtang/pull/3)不能证明新版头字段。未合入的 [#7](https://github.com/mmicko/prjtang/pull/7)指出旧写入器丢失部分块、未更新两项头校验，给出[两种覆盖范围](https://github.com/mmicko/prjtang/blob/ea17efdd105075a686df0dd9c3144986e2c52929/docs/architecture/bitstream_format.rst#L68-L104)。这两项假说又经 `2f663b12` 的离线 TD 对照复核。不能用只检查首帧或自写自读作为恢复证据。

- [CRC-16/UMTS](https://reveng.sourceforge.io/crc-catalogue/16.htm#crc.cat.crc-16-umts) 和 [CRC-32/MPEG-2](https://reveng.sourceforge.io/crc-catalogue/17plus.htm#crc.cat.crc-32-mpeg-2) 对 ASCII `123456789` 的独立已知值分别为 `fee8` 和 `0376e6e7`。保留原 CCITT-FALSE 和 X25 向量、序列化与旧包交接。
- 隔离交付沿用[三脚小图](../stage184/description/device.toml)，只换传输规则。头为 `lane:`、32 位低位先行的二进制文本、换行、`wire:`、第二份 32 位文本和两个换行，共 77 字节。第一项按所有实发块拼接，第二项还要包括每块前两字节大端位长。两项均排除头本身。
- 四块依次为：命令 `53 13`；真值与接线字节 `6e` 加两字节 CRC16 和四字节零（CRC16 续算命令与真值，不含外部长度）；重置 CRC16 后写 `d3 a5` 及两字节 CRC16；最后是 1,162 字节零。四项位长应为 16、56、32、9,296；整份 1,260 字节。异或改与只改逻辑字节为 `1e` 及相应校验，两种逻辑均独立穷举。恢复后字节完全一致。
- 回读需拒绝错位长、第一块命令未计入续算、局部校验错误、尾块缺失、两处错头及合法校验下的错误真值。输入端检出位长超限、未知头校验范围、过量填充，不能发布半包。普通交付与常驻交付在条件启闭、局部重置和继续计算时均须一致；缓存不能复用上一版的完整文件校验值。
- GitHub Actions 运行 `validation=pir` 及 `physical-kits`：前者覆盖 `fabric_encode`、`fabric_frame_cache`、`fabric_frames` 和独立解码；后者用两套解包程序逐项复验。原 101 字帧及四款实际器件的旧协议判据不变。

## 用公开命令从单个文件复查

[读回器的预登记](../stage196/inspect/image.md)与[双构建判据](../through197/kits/README.md#裸镜像读回预登记--2027-01-02)共用上面的入口。运行 `validation=pir` 时查 `profile-replay/frames.json` 的 `image_only`，运行 `physical-kits` 时查两份 `models/*/report.json` 的 `frames.image_only`。每次查询只把器件文件和一份裸镜像交给[隔离进程](readback.py)。

- 一字节手写样本直接输入 `6e` 和 `4e`，不调用生产器。空文件和多余尾字节被拒后，仍能只用编制包重读四行。
- 分区帧交付来自原有无布局读回。交换首两条记录、更改地址、翻转纠错位和污染填充都重算流校验；这些错误及截断均应拒绝。两项外层校验分别损坏时也应拒绝。
- 存储观察块应读到 `row_buffer` 的 9,216 个逻辑位，仅 0、26、9,189、9,215 为 1。重复主帧场景下只查首位，末帧的长度、负载、校验和填充每一处损坏都必须检出。完整文件应恢复首位、改动位和末位。

原独立读回仍负责逻辑预期和完整字节核对。传输格式合法不能判断用户想写异或还是与，也不能确认实际使用了哪个模式。

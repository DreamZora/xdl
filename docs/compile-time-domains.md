# 编译期计算：让接口和寄存器共享同一个尺寸

**只有一个尺寸要复用时，直接在签名写 `const`。** 分片控制器在端口和实现两处使用总拍数，移到签名后只保留一个定义，外部参数仍是总线位宽和字节数。若不同实参共用同一条计算规则，再考虑局部 `const fn`。例如[带标签的归约器](compile-time-domains-fold.md)按输入布局分别计算槽宽和各路偏移。

## 地址 7 和计数 8 的区别

[原版](../experiments/constant_math/hold/answers/direct/1/fragment.xdl)按输入下标输出两个寄存标志：`complete` 表示这一拍占满所有字节，`tail` 表示这是最后一拍。总线 32 位、共 32 字节时，每拍 4 字节，最后一拍下标为 7。虽然 3 位能表示全部合法下标，`beat < WHOLE` 中的上限 8 却需 4 位。额外的编码还可以检查是否越界。把宽度改成 `$bits(TOTAL - 1)` 会在旧程序比较常量 8 时被拒绝。

[原始反例](../experiments/compile_time/domains/fragment/baseline.json)另有两种失败。把普通端口的下标宽度改成 `$bits(TOTAL)`，体内的 TOTAL 在 3:25 不可见。将其改为有默认值的普通参数后，外部传入错误值 9 却能编译。最初预判到第 30 拍访问下标 7 时才会错。实际更早：第 4 拍就用独立参考里的第一个越界下标 8 探查，错误实现沿后抬高了 tail。预登记前按输入顺序修正首差检查，保留这次判断错误。

## 哪些改动改变集成接口

1. [派生量版](../experiments/compile_time/domains/fragment/derived/fragment.xum)先从 WORD_BITS 整除 8 求出每拍字节数，再分别向下、向上取整，得到完整拍数和总拍数。天生不足一拍的数据允许 WHOLE 为零。对外只暴露原有两个配置项。原式与该版本均为 16 行非空源码。
2. [函数版](../experiments/compile_time/domains/fragment/policy/fragment.xum)用对齐判断选择最后下标。只有对齐时才做精确除法，非整除取向下商。静态 `if` 在整齐输入上将末拍计作完整，不足一个字的尾拍则排除。对照为只有静态条件与预计算自然数的版本。分别为 28 和 22 行。本任务用两种商已能说明完整与部分拍数，建议直接采用第一版。
3. [记录版](../experiments/compile_time/domains/fragment/record/fragment.xum)按声明顺序打包两位状态。将 `uint[2]` 改为 `uint[$packed_width(Marks)]` 可从布局决定总宽。此前的 complete_q、tail_q 两条状态路径此时已合并为 marks_q；该路径变化来自记录改写，不能归因于宽度查询。下游硬编码的两个取位位置仍需单独检查。

[公开预期](../experiments/compile_time/domains/README.md)在 `3cef4b60` 提交。先按实际偏移逐字节分配到每次传输，独立判定被占满的项和最后一项。复用七组已公开的 F66 修改输入，另加 32 位、20 / 32 / 33 字节三组。每一档遍历整个 beat 下标空间，检查复位优先、接收、暂停和越界。第 1 拍只比较沿后。

## 输出和首差

原程序取 `5b30046c`，候选取 `26f2e6d7`。用[七种写法](../experiments/compile_time/domains/fragment/__main__.py)分别运行十档。每种共 536 拍、1,062 个沿前后观察点。冷编译、V1 连续改参与回到初始配置、原地重复时的仿真计划复用均符合预期。每份配置的解释、双 RTL 及两级 RTLIL 综合前后与逐字节参考一致。另验四路映射。语法改写与各自只使用现行机制的对照逐组比较，去掉源码注释后文本相同，无额外状态和除法或取模单元。

[逐档记录](../experiments/compile_time/domains/fragment/results.json)中的 `same_as` 只在四路文本、节点数、组合单元、级数和触发器位均一致时写入。以下为部分形状的通用组合单元 / 最长组合级数，七种写法在相同格式下结果相同。分片状态按源码消耗 2 位，Yosys 可能进一步简化。

| 位宽 / 字节 | beat 位宽 | 双 RTL、字级 | 门级 | 综合后的触发器位 |
| --- | ---: | ---: | ---: | ---: |
| 32 / 23 | 3 | 6 / 5 | 7 / 4 | 2 |
| 32 / 32 | 4 | 8 / 4 | 13 / 4 | 2 |
| 32 / 33 | 4 | 7 / 3 | 7 / 4 | 2 |
| 64 / 1 | 1 | 1 / 1 | 1 / 1 | 1 |

64 位只传 1 字节时没有完整拍，SV 综合后 `complete` 接零，仅保留 tail 寄存器。另用[定向静态选择](../experiments/compile_time/domains/fragment/partial.py)在 64 位下逐个验证 1、8、9 字节。显式判断和布尔函数选择的[结果](../experiments/compile_time/domains/fragment/partial.json)相同。1 字节时明确省掉完整拍比较，IR 从原式 16 个节点变成 15 个，但综合后仍为 1 个组合单元和 1 个触发器。8 字节时两标志相等，综合后也只有 1 个触发器。首轮定向脚本将第一组当成默认配置，错误使用 32 位 / 23 字节，被参数核对拦下，改为按实际参数决定是否走默认入口。没有把复位前的未知状态或器件时序计作通过。

- 改写后试图覆盖 `TOTAL=9`、`WORD_BYTES=4`，即使后者与实际值相同，也分别在头部 4:23 和 2:23 报 `E_PARAM`。总线误设为 31 位则在 2:46 的除号报 `E_DIV`。
- 非整齐 23 字节、每字 4 字节时，程序不执行精确除法。把 `?:` 的条件反转，报错同时指向函数内 10:38 的 `/`、实参 `last_index(n=23, size=4)` 和 3:30 的调用点。
- 交换记录两字段后寄存器仍是两位。第 2 拍接受下标 0，complete 预期为 1，实际为 0。把残缺末拍错算为完整拍，第 22 拍下标 5 的 complete 预期为 0，实际为 1。两个故障都在解释和四种输出综合前后得到相同首差。

## 复测和其他工程

[短测与复测入口](../experiments/compile_time/domains/README.md)使用普通 Rust release 构建。实测 Linux x86-64、Python 3.14.4、Icarus 12.0、Yosys 0.52。准备好 `old` 和 `x` 两个可执行文件的路径后，从仓库根运行：

```sh
d=experiments/compile_time/domains/fragment
python3 -m experiments.compile_time.domains.fragment "$old" "$x" > target/fragment.json
diff -u "$d/results.json" target/fragment.json
python3 -m experiments.compile_time.domains.fragment.partial "$old" "$x" > target/partial.json
diff -u "$d/partial.json" target/partial.json
```

- [采样归约](compile-time-domains-fold.md)在 15 档中核对两种写法各 9,388 组输入。把故障字段从一位增至两位，接口可由记录布局自动扩宽；字段交换仍须行为检查。可选编号的采样槽把同一布尔规则用于端口位宽和生成选择。
- [矩阵分块](compile-time-integration.md)收回 X、Y 两项公开配置。另用[原尺寸 N5 与跨包恢复](compile-time-domains-tile.md)核对整除与双轴尾项两种形状。三版各 171,342 拍，保留每档 2,100 个 INT32 和完整字节检查。原尺寸任务未重跑器件时序或外部综合。

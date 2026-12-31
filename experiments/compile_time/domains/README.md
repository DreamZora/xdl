# 编译期计算：公开工程对照

基线程序和原始工程取 `5b30046c`。这里复用的工程已公开，只能作为[第二轮对照](../../../docs/circuit-validation.md#四轮验证与收录条件)。按[设计约定](../../../docs/compile-time.md)先检查接口、时序和故障，再看改动成本。选择每档的独立输入和期望，不用基线程序输出充当标准答案。

## 先区分签名与实现

原[字节分片控制器](../../constant_math/hold/answers/direct/1/fragment.xum)在签名和模块体两次计算总拍数。节拍选择、两侧标志和复位行为沿用[按字节分配的独立参考](../../constant_math/hold/fixtures.py)。使用原有七档，另测 32 位总线的 20、32、33 字节。这三个输入覆盖恰好 5 拍、恰好 8 拍、刚进入第 9 拍。逐一访问所有地址，包含最大合法值、越界和暂停，逐沿对照两个输出。以可覆盖的派生参数替代重复计算时，外部把 32 字节的总拍数指定为 9，预期应能观测到最后标志错误；若只用末地址算位宽，在 8 拍档与完整拍数比较时须诊断常量装不下。

对照项按次序切换：

1. 只将总拍数放到签名的私有常量，保留两个状态、比较式和端口。外部不能传入该常量。公开参数应仍只有 WORD_BITS 与 BYTES。
2. 另用局部编译期函数区分整组与非整组。只在没有余数时使用精确除法，强制计算另一分支应在非整组样本中报错。静态选择单独处理没有完整字的情况。
3. 将标志改为有序记录，比较明确的两位寄存器和从记录查出的打包宽度。分别查外部端口顺序、实际状态路径、两位总宽以及字段交换后的可观察错误。不能由总宽相等推断两字段含义相同。

每个正常配置分别核对解释、映射、Verilog、SystemVerilog、字级与门级 RTLIL 的综合前后行为。记录通用触发器、组合单元、错误诊断和首次失配。新增容量或延迟判为失败。拒绝用例不计正常硬件回放。时钟频率与器件面积不由通用综合推断。

## 短测和全量复核

令每拍 32 位、总长度 32 字节。第三拍接受下标 7，会同时置 complete 和 tail。第四拍在下标 8 停顿，保持两位；第五拍接收该无效下标后清零。这条路径只用到单个开发版 `xumi` 及显式输入。

```sh
x=target/release/xumi
d=experiments/compile_time/domains/fragment
"$x" "$d/derived/fragment.xum" -P BYTES=32 --sim "$d/short.jsonl"
"$x" "$d/policy/fragment.xum" -P BYTES=32 --sim "$d/short.jsonl"
```

[完整对照](fragment/__main__.py)按组比较。原 `inline` 对照仅换 `$uint_bits` 的 `named` 和移到签名的 `derived`。旧版 `manual` 用两个预计算数是否相等作为静态条件，对照含编译期函数的 `policy`。最后，`record` 中的显式 `uint[2]` 对照 `packed` 中的 `uint[$packed_width(Marks)]`。后三种控制写法由原文件唯一匹配的源码替换产生。每组都保留原有硬件表达式和具名绑定。

用 Linux、Python 3.11+、Icarus 和 Yosys，从仓库根执行。下列命令假定 `old` 是从 `5b30046c` 构建的程序的路径。每份设计都要检查全部原始轨迹、地址位宽、特化参数、寄存器路径、综合代价与映射。各个子任务独立运行，不共用上次生成的文件。

```sh
python3 -m experiments.compile_time.domains.fragment.original "$old"
python3 -m experiments.compile_time.domains.fragment "$old" "$x" > target/fragment.json
```

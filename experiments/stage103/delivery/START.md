# XDL 本地候选 · Linux x86-64

`candidate.json` 的 `commit` 标识本次构建。程序仍显示 `xdl 1.0.1`，与原私有发行包同版本号，不能用版本号代替签收记录。请把候选解到新目录，保留旧工程、锁和旧安装。

在解包目录执行下列命令。输入文件、标准库和可选依赖都在包内。命令行编译和解释仿真只调用 `xdl`。

```sh
./xdl examples/blink/next.xdl -P CLK_HZ=6 --sim examples/blink/short.jsonl
./xdl examples/native/BlockFold.xdl --sim examples/native/short.jsonl
./xdl examples/std/LimitStage.xdl --library-root stdlib --sim examples/std/short.jsonl
./xdl examples/std/Blend.xdl --library-root stdlib --sim examples/std/blend.jsonl
./xdl examples/std/conveyor.xdl --library-root stdlib --sim examples/std/conveyor.jsonl
./xdl examples/std/Field.xdl --library-root stdlib --sim examples/std/field.jsonl
./xdl examples/std/readout.xdl --library-root stdlib --sim examples/std/readout.jsonl
./xdl examples/user/Use.xdl --library-root examples/user/libs --sim examples/user/short.jsonl
./xdl examples/stage54bind/Bank.xdl --extension examples/stage54bind/local --sim examples/stage54bind/short.jsonl
```

依次检查 5、6、10、6、20、7、4、2、4 个采样。去掉库根或扩展目录会收到 `E_IMPORT`。将分频器参数恢复默认值会在第 4 拍报 `E_MISMATCH`，改回 6 后重跑。

```sh
./xdl examples/std/Blend.xdl --library-root stdlib --emit sv > Blend.sv
./xdl examples/std/Blend.xdl --library-root stdlib --emit v > Blend.v
./xdl examples/std/Blend.xdl --library-root stdlib --emit rtlil > Blend.il
./xdl examples/std/Blend.xdl --library-root stdlib --emit gates > Blend.gates.il
./xdl examples/std/Blend.xdl --library-root stdlib --emit sources
```

四级例子 `conveyor.xdl` 依次连接 `skid`、`cut_ready`、`fifo` 和 `sync_fifo`。第 9 拍沿后输入停止就绪，第 12 拍同步复位取消积压，第 15 拍沿后新队首为 167。观察 `hops` 从高到低的三位可知相邻两级之间哪一处握手成立；复位沿不计交付。

`Field.xdl` 从 8 位数据的指定偏移量读取 3 位。偏移量 5 有效，6 和 7 会越界。用 `valid` 区分合法的零和被拒绝的读取。`readout.xdl` 选择三个两位字并输出独热码，输入 50 的第 1 路为零，索引 3 也输出零，但只有前者的有效位为 1。

## 从原私有版迁移

1. 可先保留旧版的调用方和整个旧根，用新程序验证。迁移到候选库时将 `std.flow` 的 `XStored` 改为 `stored`，将 `std.numeric` 的 `XExtend`、`XNarrow` 改为 `extend`、`narrow`。参见 `examples/std/LimitStage.xdl`。显式路径导入还要核对库声明和文件名。
2. 新增用法见 `examples/std/Blend.xdl`。内建词用小写别名，例如 `import std.bits as bit_ops`。按 `--emit sources` 检查依赖，核对生成硬件的模块名和源码映射，再用工程自己的构建工具更新锁。合法参数超出声明的测试范围会提示 `NOTICE N_UNVERIFIED_PARAMS`；例如 `./xdl stdlib/std/stored.xdl -P W=17 --emit signature`。非法结构如 `narrow` 的 N 大于 W 仍拒绝。
3. 回退时恢复旧版程序、库、调用者和对应锁，重新生成所有输出。

## 使用范围

单程序提供默认特性的解释仿真和四种通用输出。门级 RTLIL 尚需按目标工艺映射。示例扩展只演示本地包的显式传入和逻辑仿真。器件布局、时序和物理模型须另行验证。此包不含 ORC、外部 EDA 工具或包管理器。权利范围见 `RIGHTS.md`，依赖见 `dependencies.json`，第三方声明、对应源码和重链接说明见同修订的材料包。

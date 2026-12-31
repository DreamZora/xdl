# 让同一个寄存器组保持标签和基础字

[通用保持槽](tagged_word.xum)同时采样一个标签和一个基础字。标签可以是任意载荷，数值端要求 `type(word)`，拒绝把枚举的首项或整份记录的零位型当作数值零。上升沿同步高复位优先；使能时覆盖，两者不会分别更新。每个实例保存 `$packed_width(Tag) + $packed_width(Value)` 位，无旁路。零检测组合地读出已保存的值。

## 直接运行

在仓库根用开发版 `xumi`。倾角输入是 5 位补码的位型，16 表示 −16。第 3 拍暂停，所以直到第 4 拍才读到已校准的零。

```sh
d=experiments/stage131types
target/release/xumi "$d/tilt.xum" --lib "$d/tagged_word.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"update":1,"source_id":3,"angle":31},"expect":{"axis":0,"reading":0,"negative":0,"level":0}}
{"inputs":{"rst":0,"update":1,"source_id":3,"angle":16},"expect":{"axis":3,"reading":16,"negative":1,"level":0}}
{"inputs":{"rst":0,"update":0,"source_id":5,"angle":0},"expect":{"axis":3,"reading":16,"negative":1,"level":0}}
{"inputs":{"rst":0,"update":1,"source_id":5,"angle":0},"expect":{"axis":5,"reading":0,"negative":0,"level":1}}
JSON
target/release/xumi "$d/route.xum" --lib "$d/tagged_word.xum" --emit ir
```

- [倾角记录](tilt.xum)：`Axis` 记录和带符号读数一起更新。复测穷举 1 位、5 位读数及所有轴编号和校准位。65 位另取零、1、最大正数、最小负数及其后继、−1。
- [路由许可](route.xum)：两个实例分别记住有额度的流类别和暂停标志所属的类别。额度非零且类别有效时可通行，若该类已暂停则禁止。枚举编码 3 不发放许可。1 位和 4 位额度均遍历类别、额度、暂停和两路写使能。默认额度与暂停均为一位，但分别是 `uint[1]` 和 `bit`，IR 中有两份不同的子模块特化。
- [位宽对照](width/)也用泛型标签，数值端改为 `uint[W]`。按原有语法显式转换，不改采样沿、状态、输入或判据。

## 复跑公开对照

宿主检查使用 Python 3.11+ 标准库、支持非特权用户命名空间的 Linux x86-64、bubblewrap、Yosys、Icarus Verilog 及 vvp。在仓库根执行：

```sh
cargo test --locked --test word_payloads --test payload_types --test interface_payloads
python3 -m experiments.stage131types target/release/xumi > target/stage131types.json
cmp experiments/stage131types/results.json target/stage131types.json
```

[检查程序](__main__.py)在临时目录里修改默认宽度，用[隔离入口](../iteration/standalone.py)只挂入 `xumi`、基础动态库、两份 Xumi 和输入。无仓库、Python 或包缓存。每档在同一个 `--session-v1` 进程中执行首次请求、重复请求、故障编辑、撤回；要求故障使进程退出码为 1，撤回后轨迹与全部产物恢复。复用[四格式验收](../stage107/__main__.py)，在宿主逐一检查独立语法模式、顶层引脚顺序、综合前后的实际仿真及综合成本。运行用户命令不需要这些开发依赖。

[逐档结果](results.json)和[语义及故障说明](../../docs/stage-131-types.md)列出如何区分静态拒绝和首个错误采样。通用综合资源取 Yosys 0.52；不同综合器版本应按同一版本下两种写法的实际差异分析。

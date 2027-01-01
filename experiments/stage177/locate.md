# 从外部诊断反查源码和实例

判据基线为 2006bbf6。先用旧的单目标、双目标和四格式入口生成真实产物。查询只读入当前源码、映射和给出诊断的那份文件；无须 EDA 工具，不执行日志中的命令。

```sh
x=target/release/xumi
out=$(mktemp -d)
d=examples/mapping
set -- "$d/TraceTop.xum" --lib "$d/TraceLane.xum"
"$x" "$@" --emit sv --map -o "$out/top.sv"
"$x" wave locate "$@" --map "$out/top.sv.map.json" --target sv \
  --rtl "$out/top.sv" --line 1 --column 8
```

## 先固定独立预期

- 默认 A、B 两路都是步长 1。第 1 行第 8 字节是共享定义的模块名。应返回 `TraceTop.left` 和 `TraceTop.right` 两个实例，不能因排在前面就把错归给左路。加 `--instance TraceTop.right` 应只保留右路。换右路步长后不允许再沿用原映射。
- 从实际 SV / Verilog 查找 `assign a = left$value;` 的右值，须指回 [TraceTop.xum 第 9 行](../../examples/mapping/TraceTop.xum#L9)。列从 1 起，分号不属于该右值。调用行的多个具名端口不能合并成一处；定位 `.data(` 中的名应回到对应调用行。关闭源码注释不改变上述含义。
- 两种 RTLIL 中，从 `connect \a \left$value` 反查同一驱动。直接网表只承诺行或行区间，不能凭列号推算源位。首个同步复位触发器所在行同时对应寄存器的更新与复位，并能命中实际单元。RAM 字线与原始存储声明的对应关系也须保留。
- 期望未标记行返回 `unmapped`，不能向相邻行猜测。多处或多实例返回 `ambiguous`。若整图索引超预算而省略，未指定实例时应提示 `needs_instance`；可沿显式路径逐级核对。在输出范围外、实例不存在或实例对应另一特化时不提供误导性的唯一位置。
- 用注释变化、重复 JSON 键、错误坐标、混用目标和文件尾部改动验证失效。不匹配的映射或字节必须在给出位置之前失败，恢复原件后同一查询重新通过。

执行入口：`cargo test --locked --test wave_locate`。测试从实际文本找诊断位置，以手写的接线和源码行号核对，不用待查映射里的行列来构造预期。

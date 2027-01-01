# 在首差处停下，回查实际实例

从技能根目录运行，`x` 指向受测的 `xumi`。不确定故障在哪一拍时，记录首差及前两行：

```sh
p=assets/pair
w=$(mktemp -d)
set -- "$p/counter_pair.xum" --lib "$p/fault/counter.xum" --sim "$p/test.jsonl"
"$x" wave "$@" --probe counter_pair.left.count --probe counter_pair.left.take \
    --on-failure --history 2 --out "$w/bad.vcd" > "$w/first.json" || test "$?" = 1
"$x" trace "$@" --mismatch "$w/first.json" --history 3 --json
```

第 4 拍沿后 `a` 应为 0、实为 1，退出 1。看 `bad.vcd.json` 中的 `signals` 和 `window`：第 2～4 拍对应逻辑刻度 2～7。第 4 拍沿前 `take=0`，错误版本选择了保持。把故障文件换为[修正版](../assets/pair/counter.xum)，再用新路径运行仅失败采集，应返回 `passed`、`wave=null`。

已知时间范围则用 `--from`、`--to` 代替失败触发。核对旧文件时用同一命令加 `--check`，不覆盖原件：

```sh
set -- "$p/counter_pair.xum" --lib "$p/counter.xum" --sim "$p/test.jsonl" \
    --probe 'counter_pair.left.count[1:0]' --from 3 --to 4 --out "$w/fixed.vcd"
"$x" wave "$@"
"$x" wave "$@" --check
```

- 指定完整层次，可重复选 `--probe 'top.u.q[1].data[7:4]'`。生成实例可用源码下标 `top.u[1].q`，从索引的 `signal` 读取展开路径。不给探针默认取顶层端口。也可用 `xumi wave xumi.toml --config NAME --events input.jsonl --out case.vcd`。
- `--events` 显式输入时钟；第 n 行提交前为 `2(n−1)`，提交后为 `2(n−1)+1`，不是纳秒。`--sim` 不推断隐式时钟电平；组合样本和首个复位样本只有后相位。`x` 是未知位，不能补零。
- `observed` 表示没有逐行核对全部沿后预期。检查故障原件时 `verified=true` 表示文件匹配，故障仍退出 1。输入变化或文件受损报 `E_STALE`，换新路径重采。

外部工具报位置时，把原始 RTL、映射和生成时的设计参数一起传回。以灯的模块名为例：

```sh
s=assets/blink/blink.xum
"$x" "$s" --emit sv --map -o "$w/blink.sv"
"$x" wave locate "$s" --target sv --rtl "$w/blink.sv" --map "$w/blink.sv.map.json" \
    --line 1 --column 8
```

行和字节列从 1 起；`rtlil`、`gates` 只按行定位。仅 `unique` 是唯一答案。`ambiguous` 或 `needs_instance` 时用实际的 `--instance TOP.PATH` 缩小范围；生成实例可用 `--instance 'top.u[1]'`，返回映射中的展开路径。`unmapped` 时不要猜相邻行。

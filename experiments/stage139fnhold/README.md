# 第 139 阶段：备用读数与邮箱维护

两个站点只有备用站在线。即使偏好主站，也必须一起切换至备用站的记录、修正值和年龄。记录 9 的低位表示故障，四位补码 8 表示 −8；下一拍停止采样时，告警与读数都要保持。

```sh
xumi=target/release/xumi
d=experiments/stage139fnhold
"$xumi" "$d/generic/selector.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"sample":0,"prefer_spare":0,"online":0,"live":0,"spare":0,"live_bias":0,"spare_bias":0,"estimate":0,"last_tick":0},"expect":{"recorded":0,"correction":0,"negative":0,"age":0,"stale":1,"alarm":0}}
{"inputs":{"rst":0,"sample":1,"prefer_spare":0,"online":2,"live":2,"spare":9,"live_bias":0,"spare_bias":8,"estimate":1,"last_tick":14},"expect":{"recorded":9,"correction":8,"negative":1,"age":14,"stale":0,"alarm":1}}
{"inputs":{"rst":0,"sample":0,"prefer_spare":0,"online":1,"live":2,"spare":0,"live_bias":0,"spare_bias":0,"estimate":1,"last_tick":0},"expect":{"recorded":9,"correction":8,"negative":1,"age":14,"stale":0,"alarm":1}}
JSON
```

从仓库根运行。程序来自本次构建，也可以换成冻结候选。把 `generic` 替换成 `original` 可运行同一组输入的[显式写法](original/selector.xum)。

## 复测两轮

宿主需要 Python 3.11+、Linux x86-64、bubblewrap、Yosys、Icarus Verilog 和 vvp。Python 只编排验收。开发基线 `147caff2`，[预登记](../through142/README.md) `6b5983b0`，详细[判据](spec.md)、[输入与故障](oracle.py)和[统一题面](edit/task.md)于 `53c1b941` 封存。

```sh
python3 -B -m experiments.stage139fnhold "$xumi" >target/hold139fn.json
diff -u "$d/results.json" target/hold139fn.json
```

- 第三轮：`--session-v1` 分别用常驻会话与新进程核对改宽、交换字段、注错和撤销。单独在隔离环境挂载程序、Linux 运行库、源码和向量，核对同宽异型拒绝与修复后的导出和波形。
- 第四轮：用改前模板复现首错，然后回放两份独立答卷，核对修改范围及隐藏样本。重放不产生新的独立答卷。
- 两轮都对照沿前、沿后预期，首拍只看复位后的值。Verilog 与 SystemVerilog 分别用各自语言模式单独解析后再接测试台。两级 RTLIL 经 Yosys 转为 Verilog 回放。四种输出还要逐一执行 `synth -flatten -noabc`，再核对实际引脚及状态位数。

见[验收报告](../../docs/stage-139-fn-hold.md)。

## 保存至反馈的耗时

使用同一 release 构建。选一颗允许使用的逻辑 CPU，在两个写法间交错运行 101 对，并轮换新进程与已启动进程的先后顺序。以下示例使用 CPU 24。

```sh
taskset -c 24 python3 -B -m experiments.stage139fnhold.measure "$xumi" >target/edit139fn.csv
```

每轮先把补码从 4 位改为 65 位，再误接同宽记录、只撤销错接、最后恢复 4 位。用 `--session-v1`，从写文件前到宿主确认四拍独立预期或 `E_TYPE` 指向正确参数。新进程每次计入启动；常驻进程首请求另列，第 1～101 轮复用同一会话。取 `checked_ns` 升序第 51、96 项为 P50、P95；`peak_kib` 是读取响应后 Linux 的进程峰值 RSS，常驻进程会继承先前请求的高水位。

若改宽的 P95 在两次采样中都升高，可单独检查常驻会话，加入第二个显式版作为波动对照。每个会话仍依次经历改宽、注错、撤销错接、恢复原宽，三个会话轮换六种先后次序各 17 次。仅记录 102 次改宽，P50 取第 51、52 项平均，P95 取第 97 项。用 Linux `/proc/PID/schedstat` 在每次测量外读取进程 CPU 时间和调度等待差量，两者与 `checked_ns` 的采样边界不同。

```sh
taskset -c 24 python3 -B -m experiments.stage139fnhold.tail "$xumi" >target/tail139fn.csv
```

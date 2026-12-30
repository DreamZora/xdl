# 并行表计与窗口统计

[独立判据](spec.md)和[配对任务](edit/task.md)在实现冻结前登记。开发基线为 `3f2e46a8`。独立的[整数预期](oracle.py)以固定种子运行，按无符号与补码两种含义逐项相乘、全精度求和后才做输出编码。N 从一项到五项，系数和样本不同宽；隐藏窗口按数据损坏位选择修复字，再做两种位宽扩展和求和。

仅生成公开题面时，从仓库根运行 `python3 -m experiments.stage145hold.public`。不调用编译器，输出三行检查向量。

## 显式写法

默认三路原始码都是 5 位全一，系数都是 3 位全一。无符号和为 3×31×7=651，压差和为 3×(−1)×(−1)=3。按低位在前分别打包三份 217、三份 1，每项占 8 位。直接从仓库根运行：

```sh
x=target/release/xdl
d=experiments/stage145hold
"$x" "$d/explicit/calibrate.xdl" --sim - <<'JSON'
{"inputs":{"raw":32767,"gain":511,"active":7},"expect":{"flow":14277081,"drop":65793,"total":651,"pressure":3,"flow_low":11,"drop_low":3}}
JSON
```

复测第三轮的旧程序时，普通版与静态版分别运行：

```sh
python3 -B -m experiments.stage145hold "$x" --baseline
python3 -B -m experiments.stage145hold "$jit" --baseline --static-orc --simulation-only
```

宿主需要 Linux、Python 3.10+、bubblewrap；完整硬件回放还需 Icarus、vvp 和 Yosys。临时隔离项目只含源文件、输入和可执行文件，普通版另挂载系统运行库。每份源码执行参数切换、撤销与错误恢复；解释或 ORC 每次比较各自独立期望。四份输出分别在综合前后逐项回放，双 RTL 在接入测试台前单独解析。`--simulation-only` 不执行硬件回放。

## 迁移测量协议

冻结候选后用同一份 release 的两份独立副本，在允许的一个逻辑核上执行：

```sh
taskset -c 8 python3 -B -m experiments.stage145hold.measure "$x" > target/meter.csv
```

每种写法先建立初始会话，再交错 101 轮：原码从 5 位增至 65 位、误将压差输出接成同宽无符号、还原签名、撤销改宽。新进程和常驻 V1 均从保存源文件前计到读完整个响应并核验五个输入或诊断为止，首请求单列，按升序第 51/96 项报告 P50/P95。每批运行另记进程 VmHWM。结果限此输入和环境，不等价于 AI 或人工效率。

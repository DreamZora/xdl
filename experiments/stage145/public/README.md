# 图像残差与队列预留的数值泛型对照

## 只用一个 xumi 试三拍

[残差模块](generic/energy.xum)的默认输入是三项 3 位补码。第 2 拍的 256 表示 `[0,0,−4]`，增益 7 表示 −1；第 3 拍的 292 表示 `[−4,−4,−4]`，增益 4 表示 −4。第二次加权结果是 32；如果先把 −8 截成 3 位，结果会错成 0。

```sh
d=experiments/stage145/public
target/release/xumi "$d/generic/energy.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"sample":1,"errors":226,"gain":4},"expect":{"peak":0,"balance":0}}
{"inputs":{"rst":0,"sample":1,"errors":256,"gain":7},"before":{"peak":0,"balance":0},"expect":{"peak":16,"balance":4}}
{"inputs":{"rst":0,"sample":1,"errors":292,"gain":4},"before":{"peak":16,"balance":4},"expect":{"peak":16,"balance":32}}
JSON
target/release/xumi "$d/generic/reserve.xum" -P W=5 --emit sv
```

## 公开判据

旧程序 `3f2e46a8`。[图像行的边缘与峰值](explicit/energy.xum)和[三路队列预留](explicit/reserve.xum)都对三项做逐项变换和归约，再用保留进位的加法及不截位的乘法计算结果。两份工程分别验证有符号与无符号运算。共享的是数值规则，不共享模块间声明。三项不为二次幂，归约时必须留下末项。

- 图像的三个残差均为 W 位补码。取三者平方的最大值，另将两端之和乘以 3 位补码增益。未采样的拍保留两个结果。第 2 拍只有最右端取最负值，增益为 −1；用左端代替右端应在该拍沿后将 `balance` 从 2^(W−1) 错算为 0。第 3 拍两端都取最负值、增益 −4，检查全积与符号扩展。
- 预留请求同时送往三路队列。每路用 W 位无符号数报告剩余成对的槽位数。头部和载荷占用的槽位总数不超过任一路可用量才可批准；批准时以步长换算传输字节数，否则不传输。第 2 拍头部占一槽、载荷为零、三路都没有空位；把头部误换为载荷会在该拍沿后把 `granted` 从 0 变为 1。第 3 拍以满量程请求恰好占满三路，单槽 7 字节；W=2 和 W=5 时积的最高位为 1。
- [独立模型](oracle.py)按整数计算，只有送入或观察补码时才转为无符号位型。W 分别取 1、2、5：宽加结果为 2、3、6 位，乘法另一输入始终为 3 位。每档 257 拍，含暂停或无请求和重复复位。检查实际引擎、冷热一致、上述同型错误的首差与恢复，以及仅翻转乘数符号类型时的编译拒绝。
- 双 RTL 独立解析，字级与门级 RTLIL 各自读回；每种格式在通用综合前后分别核对 513 个时刻，记录引脚、寄存器位数、组合单元与最长组合路径。新接口还要拒绝无类型线索的调用，手动指定合法类型后可重放。仅用于公开对照，不能代替独立保留题。

## 复测

从仓库根运行，宿主需 Linux、Python 3.11+、bubblewrap、ldd、readelf、Icarus 和 Yosys。仅传入可信程序。`jit` 为启用 LLVM ORC 的候选；`old` 为第 143 阶段 `3f2e46a8` 的静态 ORC 版。要重放[两种写法](results.jsonl)可只执行前两条命令。

```sh
python3 -m experiments.stage145.public "$jit" --jit >target/paired145.jsonl
cmp experiments/stage145/public/results.jsonl target/paired145.jsonl
python3 -m experiments.stage145.public "$old" --baseline --jit >target/baseline145.jsonl
cmp experiments/stage145/public/baseline.jsonl target/baseline145.jsonl
```

[V1 隔离回放](__main__.py)只挂载程序、必需的系统运行库、Xumi 和已知输入，不挂载仓库。静态版无需系统运行库。硬件检查在宿主机[核对 CLI 导出](../../stage107/__main__.py)与隔离会话的实际产物一致，再用 Icarus 和 Yosys 复查两种语言模式及综合前后结果。还将两份泛型工程依次覆盖到同一个未保存文件名，交替切换三档参数并撤回，对照独立干净进程的全部产物和轨迹。只需软件复测时可加 `--simulation-only`。去掉 `--jit` 只测试解释器。

[旧版实测](baseline.jsonl)中，6 档各通过两种引擎和 8 条硬件回放路径。声明的寄存器位数从硬件 IR 统计；综合可能减少位数。队列空位总是成对，故 `room` 最低位可化为零。不能将声明状态量直接当作综合后触发器数量。

## 把一个乘数从 3 位改为 4 位

`W=2` 时，乘法器两输入的原始位宽均为 3。分别把增益与字节步长扩大到 4 位，保留完整乘积。公共修改只改变三个地方：乘数端口、结果端口与结果寄存器。第 3 拍输入最负增益 −8 或最大步长 15，结果分别应为 32 和 90。前者由 (−2−2)×(−8) 得到，后者由 (3+3)×15 得到。未同步旧显式函数的乘数宽度和返回位宽必须在编译时拒绝。新写法应只需上述三个修改，不改变函数、调用和连线；撤回到 3 位后，第一次输出和四份硬件产物都必须与原来一致。

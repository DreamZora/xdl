# 窗口移列与告警重排

这是第 144 阶段的第二轮公开对照。原生运行只需一个 `xumi`。以下是预先确定的判据：

- [图像窗口](plain/window.xum)由每行独立的移位队列组成。每个有效沿同时接收 R 个像素，把最新列放在每行右端。第 0 行第 0 列位于最低位。暂停时不前移；同步复位优先。用 1×1、2×3、3×5 窗口核对 113 拍，像素亮度宽 1、3、9 位，另有一位质量标志。前八拍不复位，检查冷填充后的每一位。错用当前列代替右邻时，原本应前移的内容滞留。
- [告警重排](plain/switchboard.xum)把六个来源的有符号修正、错误标志和源号锁存在同一快照中。记录端按 3、0、4、1、1、5 的顺序取前 N 项，各自独立屏蔽；2 号源禁止流出。激励包含所有掩码。用 1、5、6 个接收端核对 133 拍，修正值宽 1、4、19 位。将第一个输入改接 2 号源，不能靠同宽类型检查发现。
- [独立模型](oracle.py)按行队列和来源到接收者的反向路由计算结果，不读取生成的位段表达式。三种写法均须核对沿前、沿后、逐位未知和已知零、状态位、组合单元及逻辑级数。双 RTL 单独解析；与两级 RTLIL 分别做综合前后回放。硬件是通用网表，不推断器件时序。
- [模板对照](templates/)由 `xumi expand` 生成一次 `array_of` 的完整列表；参数改变需重新生成再编译。两个模块的寄存器、采样时刻和引脚必须保持不变。

## 直接运行

从仓库根执行。第 2 拍把 `0xfb`、`0xbb` 两份记录送入第 3、1 号来源。第 4 个接收者和第 5 个接收者都能看到第 1 号来源的记录。第 3 拍只开接收掩码 9，同一个来源只有一份记录仍可见。第 0 项的 4 位补码修正值是 −1，引脚上为 15。

```sh
d=experiments/stage144public
target/release/xumi "$d/collect/switchboard.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"capture":1,"incoming":0,"permit":31},"expect":{"correction":0,"critical":0,"view":0}}
{"inputs":{"rst":0,"capture":1,"incoming":4211129088,"permit":31},"expect":{"correction":15,"critical":1,"view":806296223995}}
{"inputs":{"rst":0,"capture":0,"incoming":0,"permit":9},"expect":{"correction":15,"critical":1,"view":3137339643}}
JSON
target/release/xumi "$d/collect/window.xum" -P R=3 -P C=5 -P W=9 --emit sv
out=$(mktemp -d)
target/release/xumi expand "$d/templates/window.xum.in" -P R=3 -P C=5 -P W=9 \
  -o "$out/window.xum" --compile
```

## 完整复测

使用 Linux、Python 3.11+ 标准库、bubblewrap、ldd、readelf、Icarus Verilog、vvp 和 Yosys。只对可信的本机程序运行。编译器的仿真与未保存修改在隔离环境执行；宿主独立发起模板生成、读取映射并回放四种硬件产物。

```sh
python3 -m experiments.stage144public "$jit"
```

指定带 ORC 的程序，传 `--interpreter-only` 可单独复核普通构建。传 `--baseline` 跳过 `array_collect`，供第 143 阶段程序对照。仅检查仿真、冷启动已知掩码、源位置及反例恢复时加 `--simulation-only`，不计硬件回放。各档输出一条 JSON，列出节点数、位宽合计、逐格式综合计数和两档默认参数的首差。详见[结果](../../docs/stage-144-public.md)。

# 延迟采样与有序交付

[光电采样](pixel_delay.xdl)的有效位与五位读数同时到达；[派工](dispatch.xdl)的两个标号槽按先后顺序释放。两个电路都只用上升沿、同步高复位和普通 XDL。`clear` 是取消脚，高时清空旧项并抑制新项，不是保持。每条输入对应一次上升沿，样本号从 1 开始。

## 从仓库根复测

需要 Python 3.11+、已构建的开发版 `xdl`、Yosys 0.52、Icarus 与 vvp。

```sh
python3 -m experiments.stage118.cases --compiler target/release/xdl
```

[入口](__main__.py)逐项核对解释结果、四种导出综合前后的真实引脚、故障触发位置和原电路恢复；比较检查前后导出的四份硬件文本。形式工具可返回不同的见证，因此每份反例都重放至该见证的首差，不能只比较两次运行得到的激励字节。

[实测记录](results.json)使用工具修订 `67728bec` 与编译器基线 `90e451d3`。光电采样 4,105 拍、派工 1,452 拍，每条路径分别核对 8,209 和 2,903 个沿前/沿后时刻。派工接受 726 项，交付 722 项，复位和清空各取消两项，同时收发 240 次。同步复位拍不计交付，即便沿前还看得到旧输出。

| 在公开输入中注入的错误 | 第一个判错点（沿前） | 其他判据为何放过 |
| --- | --- | --- |
| 读数少经过一级 | 第 4 拍，`pixel` 应为 3，得到 10 | `good` 到 `valid` 的延时仍正确 |
| 满队时交付后来的编号 | 第 4 拍，`retire_id` 应为 3，得到 9 | 总数并未减少 |
| 等待时用输入总线驱动输出 | 第 4 拍，应保持上拍显示的 9，得到 3 | 只在交付时检查则顺序正确 |
| 第一次出队就清空两个槽 | 第 6 拍，编号 9 超期 | 第 4 拍的唯一一次交付同时满足两个普通响应期限 |

正确版的读数延迟在四种输出上均为 `proved`。稳定性在四种输出的复位起点下展开到 8 拍均为 `bounded`：任意初态允许出现数量为 1 却读写指针相等的情况，不能用短窗口推出不变式。两种性质各自的错误版共 8 个形式反例均在解释器重放，原电路在同一前缀内无违例；仍有待检查项的前缀单列 `pending`。

## 各个检查能看出什么

- [独立参考](oracle.py)用绝对发布时间索引读数，另用有序表保存派工号；不读设计内部寄存器。对两个控制脚分别插入取消或复位，还检查了连续读数的全部 32×32 种组合、不同标号的 16×15 种有序组合以及满队同时换入。
- `Past`：输入 `good=1` 时，第二个后继上升沿前的 `pixel` 应等于本沿前的 `code`。有效位和数据分开验。若直接跳过一级数据寄存器，`valid` 仍正确，读数先出错。打开触发条件后，轨迹截断可能留下未完成义务；无触发条件的历史比较只检查有完整历史的样本。
- `Ordered`：同沿交付先于入队，两个不同标号必须收到两次独立交付。三拍期限仅用于此处有进展保证的定向输入；不限停顿时省略期限。把双槽出队后的计数固定清零，会在第一次交付时丢掉第二项。`Response` 仍能观察到两个请求之后都有过一次响应。
- `Stable`：即便下一沿 `grant` 恢复，停顿期间给出的派工编号也必须保持不变。只核对实际交付序列会漏掉停顿时的错误。`Cover` 另查同沿换入是否发生；只用前六拍时，应报告该条件未触发。

## 在自己的测试台上重用

单独检查两级采样，可从命令行对导出的 SystemVerilog 求解：

```sh
python3 -m xdl_tools properties experiments/stage118/cases/pixel_delay.xdl \
  --past code pixel --cycles 2 --trigger good --cancel clear --formal sv --depth 8
```

派工约束可直接作用于输入记录。下例把前六拍写入临时文件，不复制任何设计代码：

```sh
tmp=$(mktemp)
python3 - <<'PY' >"$tmp"
import json
from itertools import islice
from experiments.stage118.cases.oracle import tickets
for row in islice(tickets(), 6):
    print(json.dumps({"inputs": row}))
PY
python3 -m xdl_tools properties experiments/stage118/cases/dispatch.xdl \
  --ordered issue_id retire_id --accept accepted --deliver retired --within 3 \
  --cancel clear --probe dispatch.count --sim "$tmp"
rm "$tmp"
```

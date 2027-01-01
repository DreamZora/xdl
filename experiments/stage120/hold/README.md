# 外部 IP 保留迁移：按推进次数对齐门控延时

冻结候选 `ae356c3e` 首次迁移通过。原始实现、Xumi 和绑定文件各验 440 拍；两份独立修改首稿各过 1,124 拍隐藏输入。[预登记](../../engineering/README.md) `9985029e`，基线编译器 `90e451d3`。[两级门控](delay/gated_delay.sv)、[Xumi 模型](delay/gated_delay.xum)、[独立预期及注错](oracle.py)和另一份[修改题](edit/TASK.md)在冻结前隔离准备。现已公开，只作回归。

## 两次推进之间可以停任意多拍

上升沿同步高复位先清空两级。其余拍只在 `advance=1` 时推进，`take=0` 或 `drop=1` 向流水插入空槽，否则送入带标签的补码样本。每次推进后看到上一次推进放入的槽。独立参考取本次复位以来推进历史的倒数第二项，空槽的三路输出都应为零。数据按位型比较，包括 33 位负极值。

W/T 分别为 5/3、1/2、13/4、33/1。每档 110 拍，包含两级均占用时停顿复位、连续停顿后复位与新输入同拍、无效数据和非零标签。工具提取的参数与十个端口的方向、位宽和符号均与预期一致，综合前后均与 Xumi 模型相符。[独立测试台](check.py)从同一输入分别检查 Xumi、Icarus 直接执行的外部 IP，以及 `--out` 导出的 `xumi_bound_gated_delay` 连同原始 IP；各验 440 个沿后、436 个沿前时刻，跳过首次复位前。默认档两端各为 18 个触发器、10 个组合单元。

### 在 5/3 档注入错误

| 只改外部实现 | 首次结果 |
| --- | --- |
| 参数 T 整体改名 U | `E_PARAM`，找不到 T |
| 把 `tag` 改成输出 | Yosys 先报无驱动；另给输出补上常量驱动以排除这一因素，报 `E_PORT`，模型 3:28 需要输入，实为输出 |
| `tag` 多一位 | `E_PORT`，模型 3:28 需 3 位，实为 4 位 |
| `sample` 改为无符号 | `E_PORT`，模型 3:8 需有符号 |
| `reading` 提前一级 | 第 2 拍沿后，`reading` 应为 0，实为 16 |
| 仅推进时复位 | 第 6 拍沿后，`label` 应为 0，实为 7 |
| 忽略 `drop` | 第 8 拍沿后，`label` 应为 0，实为 1 |

接口错误退出 2；行为首差退出 1，拍号、相位、输入、端口和两值均与独立回放相符。失败均未产生绑定文件。

## 修改峰值记录器

给定[新版 RTL](edit/peak.v)、[旧模型](edit/peak.xum)、[七拍公开向量](edit/public.jsonl)、[共同用法](edit/USAGE.md)。旧模型在第 4 拍沿后仍输出峰值 13，新段首样本已将外部峰值降到 5；此时模型的 `changed` 为 0，RTL 为 1。手工组先查 `level`，候选组按工具输出先报 `changed`。

隐藏输入先建立一个峰值，再遍历边界样本和两项控制，接着暂停和复位。参考按段保存样本，以整段最大值的变化判断脉冲。W=6、1、2、11 分别 401、65、257、401 拍；旧模型均在第 2 拍将相等值误报为变化。两份首稿都用接收条件与重启或严格大于的判断更新峰值，再检查新旧值不同才置位脉冲。

| 作答 | 公开回放 | 首稿隐藏通过 | 修订 / 越界改动 | 秒 |
| --- | --- | ---: | ---: | ---: |
| [手工](answers/manual/1/peak.xdl) | [58 行 Python](answers/manual/compare.py) 生成测试台、编译并比较 | 1/1 | 0 / 0 | 24.590 |
| [候选](answers/tool/1/peak.xdl) | [4 行 shell](answers/tool/replay.sh) 调用 [rtl_ip](edit/CANDIDATE.md) | 1/1 | 0 / 0 | 9.737 |

两边均将两条 `next` 改为一条 `let` 和两条 `next`，差别在于候选使用方不再维护公开测试台的引脚映射和沿前后比较。默认宽度下，外部 RTL 为 7 个触发器、42 个组合单元，两份首稿均为 7 个触发器、41 个组合单元。以上面积均用 Yosys `synth -flatten -noabc` 分别综合外部源与模型导出的 Verilog。未测器件布线、未知位和其它时钟域。

两个不继承设计上下文的新会话，先发手工组，再发候选组。每组仅见题目、给定源文件、公开向量和相应工具用法，各限 900 秒、首稿后至多两次公开反馈修订。计时从读题前到公开回放结束，包含工具等待，不计隐藏评分。模型具体修订与 token 未测；每组一份回答，不推断普遍效率。

## 复跑

在仓库根运行，需 Python 3.10+、Icarus Verilog 和 vvp、Yosys。本次为 Python 3.14.4、Icarus 12.0、Yosys 0.52。把 `--compiler` 指向待测程序；本次为 `target/engineering/base`。

```sh
python3 -m experiments.stage120.hold --compiler target/release/xumi
```

以下命令复测更名前的历史结果。请先用 `git worktree add --detach .worktrees/replay/120-hold-7eaade15 7eaade15` 检出迁移前的脚本与输入，在该独立目录中按原修订执行。

原答卷的公开回放脚本使用当时的基线路径 `target/engineering/base`。把脚本和题目放在同一临时目录；两次旧模型预期退出 1，两次首稿预期退出 0：

```sh
h=experiments/stage120/hold
d=$(mktemp -d)
cp -r "$h"/edit/* "$h"/answers/manual/. "$d"
python3 "$d/compare.py" peak.xdl
python3 "$d/compare.py" 1/peak.xdl
d=$(mktemp -d)
cp -r "$h"/edit/* "$h"/answers/tool/. "$d"
bash "$d/replay.sh" ''
bash "$d/replay.sh" 1/
```

# 第 148 阶段：给乱序结果预留位置

## 先固定判据

每笔成功发出的请求保留一个响应位置，返回顺序任意，按发出顺序交付。对照实现用一个固定三槽的显式寄存器表，分别核对：

- 存储访问：标签分配单调环回。每个已接受的读请求只交付一次带错误标志的数据；满槽可在交付沿接收新请求。插入空闲、重复及越界标签不能覆盖已完成或未分配的位置。
- 反馈计算：结果是补码样本。早到的样本必须等待前项；滤波状态只在真正交付时更新，保持背压、复位冲刷、符号位和非二次幂深度。
- 两项都由各自的事务模型预先判定行为，沿前与沿后分开检查。独立计数剩余信用及尚未返回的请求；复位沿先取消，不把已返回但尚未交付的项算作已交付。没有外部响应延迟或就绪保证时，不承诺有限等待。
- 深度 1 与 3、4 分别检查单项重用、未使用编码、整圈回卷和满槽替换。至少一处故障应改变实际交付或计数，恢复原输入后可重新核对。解释执行与双 RTL、字级和门级 RTLIL 共用预期，分列综合前后。

## 直接发出三个请求

只需 `xumi` 和 [试用库](lib/trial/credit.xum)，从仓库根运行：

```sh
x=target/release/xumi
d=experiments/stage148credit
"$x" "$d/readback.xum" --library-root "$d/lib" --sim "$d/short.jsonl"
"$x" "$d/audio.xum" --library-root "$d/lib" -P D=4 -P W=17 --emit sv
```

[十二拍](short.jsonl)中第 2～4 拍依次申请标签 0、1、2，第 5～7 拍反向返回。第 8 拍重复返回 0，拒绝覆盖。第 9 拍沿前虽然 `available=0`，已有结果 11 交付，因此仍能发出下一笔并重用标签 0。全部交付顺序为 11、12、13、255。只在非复位沿前检查握手；`after` 重新计算输入所对应的新状态，不能当成第二次接受。

## 主机复核

需 Linux、Python 3.10+、bubblewrap、Icarus 12（含 vvp）和 Yosys 0.52。宿主计算预期，用户无需生成任何中间件。编译器路径可改成解包后的程序。

```sh
python3 -m experiments.stage148credit "$x"
python3 -m experiments.stage148credit "$x" --isolated
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
python3 -m experiments.stage148credit "$jit" --static-orc
```

- 第一条按[读回模型](readback.py)和[反馈模型](audio.py)检查实际调用、类型布局、冷暖一致和故障恢复；每份 RTL 单独解析，四种输出分别在综合前后比对全部沿后和首拍以外的沿前输出。结果见 [results.json](results.json)。
- 后两条不调用外部综合或仿真器，分别在基础运行库环境运行解释器、无系统库环境运行解释器和 ORC。隔离区仅挂载程序与输入，核对缺库、非法深度、恢复、四种输出和完整仿真。另验 129 位补码字及 130 位记录。
- 追加 `--library-root stdlib` 可复验含 `std.stream.reorder` 的正式根；测试只在临时目录修改导入。交付范围与资源代价见[信用与重排](../../docs/stage-148-credit.md)。

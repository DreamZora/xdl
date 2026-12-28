# 86 / 90 保留工程

封存后仅运行 `python3 -B experiments/stage86projects/holdout/verify.py`。候选冻结后才打开本目录进行比较。封存以首次提交的目录树为准，[清单](SHA256SUMS)核对文件集合及内容，另核对三份独立向量的摘要和兼容模式逐拍结果。修改题只交给未参与调优的执行者。所有编辑、注错和恢复都在副本中完成。

## 原版约定

两路主机共享一条串行命令线。主机可逐拍更新请求与数据，只有上升沿后 `loaded` 标出的那一路算接收。编号 1 为 A，2 为 B，0 表示无。两方同时请求时 A 优先，持续竞争可能令 B 饥饿。每路 8 位。仲裁包和发送包各用一个精确库和一个目录库，索引与成员都由各自包显式声明。发送包的目录库经精确库传递导入。

- 同步高复位优先，丢弃在途帧并屏蔽接收、完成，`line` 回到空闲高。初次复位沿前不检查未知状态。
- 空闲时可无条件接收胜者，与 `tick` 无关。新帧首位在接收沿后立即可见。每帧依次输出起始 0、数据低位到高位、偶校验位和停止 1。只有 `tick=1` 才在上升沿消耗旧符号。停顿保持线路及 `owner`。后续输入变化不能修改已接收帧。
- 停止位被消耗时，`retired` 指示旧主机，可同时装入新帧。沿后 `owner` 指示新主机或空闲。接收和完成各自只报告本沿事件。

[预期](oracle.py)使用有序符号列表和主机优先顺序，独立于 XDL 的移位寄存器和剩余计数。三条轨迹各 10,101 拍，含各来源 256 种字节、仲裁、停顿、连续换帧以及中途和尾拍复位。每条接收 779 帧，完成 777 帧，复位取消 2 帧，停顿 769 拍，同沿交接 8 次。原版接收 A/B 分别 521/258，修改版为 388/391。逐拍核对全部沿前、沿后输出，首拍沿前为空。

## 冷构建与修改

从仓库根执行，Python 3.11+。原版已用静态程序 `d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168` 核对锁、三个单元、28 拍短测和完整解释轨迹。初稿顶层第 9 行第 14 列实例名 `send` 触发 `E_NAME`，改为 `sender` 后通过。没有做性能测量、硬件验证或实现修改题。

```sh
set -eu
h=experiments/stage86projects/holdout
xdl=target/p83build/one/dist/kit/xdl
python3 -B "$h/verify.py"
work=$(mktemp -d)
cp -R "$h/project" "$work/design"
p=$work/design
python3 -B -m xdl_tools project "$p/xdl.toml" --compiler "$xdl" --locked
python3 -B "$h/oracle.py" --compiler "$xdl" --project "$p"
```

按[修改要求](MODIFY.md)修改副本。保留工作树首稿、每次失败、诊断和修复。修改后旧锁须拒绝，留存原锁。显式更新短测和锁，另跑兼容轨迹。直接调用解释器不验证工程锁，须单独核对工程入口。

```sh
python3 -B "$h/oracle.py" --mode modified --short > "$p/smoke.jsonl"
python3 -B -m xdl_tools project "$p/xdl.toml" --compiler "$xdl" --write-lock
python3 -B -m xdl_tools project "$p/xdl.toml" --compiler "$xdl" --locked
for mode in modified disabled; do
    python3 -B "$h/oracle.py" --compiler "$xdl" --project "$p" --mode "$mode"
done
```

## 注错及切回判据

每项从原版开始，在副本的同一会话装入未保存编辑，再撤销。另在干净目录以同一输入独立重放。工程磁盘编辑应分别记录旧锁拒绝和显式换锁后的行为。行为错例先用无锁直接入口验证，不能用旧锁拒绝代替。拍号从 1 开始。

| 修改 | 必须发现 |
| --- | --- |
| 私有 ResolveTie 让 B 无条件优先，只保留 `choose_b = b` | 第 2 拍沿后 loaded 和 owner 由 1 变为 2 |
| Route 对调数据源 | 第 3 拍沿后 line 由 1 变为 0，编号保持 A |
| Even 输出取反 | 第 11 拍沿后 line 由 1 变为 0 |
| 私有 ResolveTie 的表达式把 `!a` 改为 `!missing` | E_NAME 指向缺失名称，保留实例路径。另在两个独立库同时引入未声明名称，核对并发和串行报告顺序 |
| 删除发送包目录库映射或增加同名异路径候选 | 缺失或歧义须拒绝。另一包的成功不能掩盖错误 |

切回时核对原锁、完整轨迹、逻辑导入边、签名、IR、双 RTL、映射与同路径冷构建一致。修改版另在竞争时强制 A 优先，第 2 拍沿后应发现错误。仅让 B 保持偶校验则第 11 拍沿后应发现错误。保留首次差异、受影响单元与未执行项。新候选若依据此题再次调整，后续复测计作回归。

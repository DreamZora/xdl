# 86d　失败后的摘要与换顶层

从[上一版 23 步](../stage86late/README.md)继续，在同一组常驻进程里追加 11 步。只验行为和构造次数。A 是静态 RC2，B 是 86d 的预算受限版。两个静态程序分别与各自带标记的临时调试程序同序执行。每步要求四条常驻回复完全相同，再对照两次静态冷建。检查每个实际构造的特化符号、当层查环路径和顺序。

## 运行 86d 前的预期

前 23 步除 B 的三次重复构造外全部对照原归档。错端口、组合环、时序冲突、增端口加时序冲突后，恢复基准并再次改端口，A 各构造 5 份，B 均应只查 Top、构造 0 份。将 Layer 两次提到顶层再切回，B 应分别重算 4、5 份。顶层同名换参还要核对逐拍行为。

| 新增输入 | 要区分的状态 | 预期构造 |
| --- | --- | --- |
| 改 Gate 让 K=1 寄存、K=2 直连，Layer 的内层 d 取 d 异或自身输出 | 两个特化名与旧版完全相同，第一次子树检查应通过，第二次在 Top.last 的内部查到环。只用 RC2 预查了定位和锁错误 | 两程序均分别构造 Gate 的 K=1、K=2 并查对应的 Layer，不能查 Top |
| 恢复，增加父输出，撤销 | 子树失败不得覆盖成功快照中的同名记录 | 恢复不检查，后两次 A 各 5 份，B 各 0 份 |
| 叶寄存输入取反，沿用旧向量，再只修正向量，给父源码加空行，最后切回原版 | 硬件和时序已经成功，仿真第 2 拍沿后需报首差。修复激励必须复用新硬件和新计划 | A 为 5、0、5、5，B 为 4、0、0、4。首差不能使新缓存消失 |
| 叶的两种特化都直连，直接改成增端口版，再撤销 | 顶层查环失败后立即进行有效编辑，不插入原状态重放 | A 均 5 份，B 为 4、0、0 |

工程工具另跑同一子树故障。缓存与干净构建都须先拒绝旧锁，变更字段为 `imports/cells/Gate.xdl/sha256`。显式申请更新后应报出与 V1 相同的组合环，原锁不得改变。恢复原件后重新验锁，查缓存命中和冷建结果。工程锁不经过 V1，两者分列。

## 从仓库根复核

离线核对 [34 步归档](responses.json.gz)和[结果](../../docs/stage-86rollback.md)只需 Python 与仓库。

```sh
python3 -m experiments.stage86rollback
python3 -m unittest discover -s experiments/stage86rollback -t .
```

实跑需准备与[静态 RC2](../stage83build/)相同的程序和[86d 构建环境](../stage86bounded/README.md)。以下示例在新目录分别生成试验程序和两份计数程序。若手头已有计数程序，直接沿用最后一条命令并传入正确路径。

```sh
python3 -m experiments.stage86bounded.build target/rollback-release
python3 - <<'PY'
from pathlib import Path
from experiments.stage86bounded import PATCH
from experiments.stage86reuse.count import compile_probe
for name, trial in (("original", False), ("bounded", True)):
    compile_probe(Path("target", "rollback-" + name).resolve(), trial, PATCH)
PY
python3 -m experiments.stage86rollback \
  --rc2 target/p83build/one/dist/kit/xdl \
  --candidate target/rollback-release/target/x86_64-unknown-linux-gnu/release/xdl \
  --original target/rollback-original/target/debug/xdl \
  --bounded target/rollback-bounded/target/debug/xdl
```

实跑逐字节核对同模式回复，再验证[预先固定的 RC2 应答指纹](./__init__.py)。归档按回复摘要去重，两份调试程序因路径嵌入允许二进制摘要变化，三份带标记的源码摘要保持固定。两个静态程序摘要必须与记录相符。加 `--out target/rollback-new.json.gz` 可将通过验证的结果另存到新文件。

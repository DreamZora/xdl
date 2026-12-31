# AXI4-Lite 互连：改一张地址表，生成硬件与 C 头文件

从仓库根运行。单主和双主各生成一套普通 Xumi，显式传入输入缓冲和仲裁器。

```sh
d=examples/interconnect
out=$(mktemp -d)
set -- --lib "$d/AxiInbox.xum" --lib "$d/BusGrant.xum"
for n in single dual; do
    xumi expand "$d/Fabric.xum.in" --config "$d/$n.toml" -o "$out/$n/Fabric.xum" "$@"
    xumi expand "$d/addresses.h.in" --config "$d/$n.toml" -o "$out/$n/addresses.h"
    xumi "$out/$n/Fabric.xum" "$@" --sim "$d/$n.jsonl"
done
```

[地址表](dual.toml)中第 `i` 行的 `BASE`、`LAST` 是端口 `s<i>` 的首末字节地址，均包含在窗口内。窗口可以乱序，但不能重叠。两个模板都会拒绝把第二个窗口起点改为 `0x800000ff`。
头文件按端口编号给出 `XUMI_S0_BASE`、`XUMI_S0_LAST`、`XUMI_S0_SIZE` 等常量。对两条展开命令追加 `--check` 可检查结果是否过期。

- [单主 9 拍](single.jsonl)：`0x100f` 命中并返回 42；`0x1010` 就地返回 DECERR，不发给目标。
- [双主 14 拍](dual.jsonl)：主机 0 和 1 同拍竞争。先把 `s2` 的读值 `0x1a2b` 交给主机 0，轮到主机 1 报地址错，最后主机 0 对 `s1` 写入，W 比 AW 早一拍接受。
- `MODE=1` 按授权轮询；`MODE=2` 固定主机 0 优先。在两条展开命令上加 `-P MODE=2` 再用轮询预期，双主第 8 拍应报 `m1_rvalid` 不符。

[AxiInbox](AxiInbox.xum) 对每个主机分别缓存 AW、W、AR。只有完整请求能参加仲裁。授权沿锁存请求、主机和独热路由，全局同时服务一笔。未选端口对返回树贡献全零。

## 单独验证 16 字节从端

```sh
xumi project examples/interconnect/xumi.toml
```

[Bank](Bank.xum) 假定上游已经选中窗口，仅按低四位重定位到 [AxiDevice](../axi_lite/AxiDevice.xum)。
[16 拍预期](bank.jsonl)使用 `0x80001000` 基址；第 8 拍读清和掩码写入同沿，返回旧值 `0x12345678`，寄存器变为 `0x00bb00dd`，副作用累计 3 次。

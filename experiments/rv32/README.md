# R0 参考合同

本目录先固定[处理器计划](../../docs/rv32-plan.md)的一个裸机程序和判错方法。[R2 的 Xumi 核](core/README.md)复用同一合同。运行独立判据单测用 `python3 -m unittest experiments.rv32.test_contract`，需要 Python 3.10+。

- `sum.S` 与 `link.ld` 固定小端 RV32I、ILP32、禁用压缩与链接松弛，4 KiB 内存从 `0x80000000` 开始，入口即首字节。用 x5、x6、x7、x28、x29，先写后读，无栈。循环倒数五次并累加，BNE 有四次跳转和一次顺序执行。
- 预期 22 次提交，按零起始序号比较 PC、指令、下一 PC、有效写回、数据读写方向、地址、字节使能与数据。最终 PC 为 `0x80000028`，不执行末尾的自跳转。实际执行 LUI、ADDI、ADD、BNE、SW、LW 六种指令。
- `0x80000100` 的初值为 `0xdeadbeef`，写入 15 后从同一地址读回并减去 14，结果写入 `0x80000108`。仅在退出字为 1、相邻保护字和其余 4 KiB 全部符合预期时通过。
- 按 `contract.py` 先核对原始轨迹，接着分别篡改首次累加的写回、重复该次提交、漏掉第一次存储。首个偏差序号必须依次为 3、4、18。额外或缺少末尾指令也要检出。

## 复现命令

在仓库根执行。实测 Linux x86-64、Python 3.14.4、Ubuntu Clang、LLD 与 llvm-objcopy 21.1.8、Icarus 与 vvp 12.0。链接器默认名为 `ld.lld-21`，若同版本命令名为 `ld.lld`，可传 `--linker ld.lld`。本实验使用独立参考工具，日常 Xumi 编译与仿真不依赖它们。

1. 取 [PicoRV32 固定修订](https://github.com/YosysHQ/picorv32/blob/ef203c2b0a3fb793280f5114941416c425c5b461/picorv32.v)，保留 [ISC 许可](https://github.com/YosysHQ/picorv32/blob/ef203c2b0a3fb793280f5114941416c425c5b461/COPYING)。运行器校验该版本的 RTL 和许可文件内容。其他文件不参与仿真。
2. 从 [Sail 0.17.1 官方发行页](https://github.com/riscv/sail-riscv/releases/tag/0.17.1)取 Linux x86-64 包。包内 `share/doc/sail-riscv/copyright` 记录模型的 BSD 两条款许可，依赖许可同目录另列。保留原包布局。运行器检查二进制散列和版本。
3. 下列命令仅首次准备外部工具时需要联网。先运行单测，再在独立临时目录完整重放。执行 `cmp` 前应确认工具链和工具名与记录一致。报告保留工具版本原文，换发行版可能需单独比较这些字段。

```sh
set -e
work=$(mktemp -d)
pico=.worktrees/upstream/picorv32-ef203c2b
# 已按双核联调说明准备此修订时，跳过下面两条命令。
git clone https://github.com/YosysHQ/picorv32.git "$pico"
git -C "$pico" checkout --detach ef203c2b0a3fb793280f5114941416c425c5b461
curl -fL https://github.com/riscv/sail-riscv/releases/download/0.17.1/sail-riscv-Linux-x86_64.tar.gz -o "$work/sail.tgz"
echo "840cc6e51834ad9ef2906bb96f948aee6d5e18ddbe6d40fc30310c58b9d8893d  $work/sail.tgz" | sha256sum -c -
tar -xzf "$work/sail.tgz" -C "$work"
export PATH="$work/sail-riscv-Linux-x86_64/bin:$PATH"
python3 -m unittest discover -s experiments/rv32 -t .
python3 -m experiments.rv32 --pico "$pico" --keep "$work/run" --json "$work/result.json"
cmp docs/measurements/rv32-r0.json "$work/result.json"
```

`--keep` 必须指定新目录，保存 ELF、原始启动镜像、Sail 配置、指令日志、总线记录和内存转储。省略则自动清理。固定的 ELF 摘要和独立机器字检查都须通过。Sail 直接读该 ELF，PicoRV32 由 llvm-objcopy 取出同一 ELF 的已装载内容，尾部补零至 4 KiB。每个外部进程限时 20 秒，超时或缺工具会报错。工具与配置固定后没有随机输入。

## 观察点

- Sail 从固定二进制的 RV32 模板关闭可选扩展和向量执行，调整物理地址宽度与主存范围。实际报告为 `rv32i_zvl32b_zvl64b_zvl128b_zvl256b`，保留长度标签。只比较本程序所用的 RV32I 行为。以 `--stop-at-pc 0x80000028` 停止，另设 40 条指令上限。从下一条执行记录得到上一条的下一 PC。另一次执行 23 条指令，额外观察末尾自跳转，验证第 22 条后的 PC。该附加指令不计入 22 条比对。
- PicoRV32 复位低有效，保持四个上升沿。启用全部通用寄存器、非法指令和对齐检查，关闭计数器、压缩、乘除法、PCPI 和自定义 IRQ。其余参数沿用固定源码默认值。在上升沿记录实际内存握手，在下降沿读取稳定的 RVFI 字段。进入末尾自跳转地址即终止，限 512 拍。两组测试分别令存储每拍就绪，或仅在从 0 开始计数的 3 的倍数拍就绪。
- 分别核对独立预期、Sail 与 PicoRV32 的提交记录，另查数据口实际传输。取指的拆分粒度和预取次数不要求相同。两个引擎都要比较完整 4 KiB 内存。访问仅含对齐整字，所以 Sail 的 32 位读写在对照表中使用四字节使能。未知的有效数据、异常和缺失的完成记录不能通过。

## 本轮结果

[原始报告](../../docs/measurements/rv32-r0.json)保存版本、输入与结果散列、逐条提交和总线事件。两组 PicoRV32 重放分别用 84 拍与 92 拍，各 22 条提交与 Sail 及独立预期一致。每组两写一读，4 KiB 末态一致，退出字为 1。三类轨迹注入均在指定序号首次检出。另启用 [PicoRV32 内建故障](https://github.com/YosysHQ/picorv32/blob/ef203c2b0a3fb793280f5114941416c425c5b461/picorv32.v#L2020-L2024) `PICORV32_TESTBUG_004`。内存仍完全正确，首条 RVFI 记录中 x5 的值从 `0x80000000` 变为 `0x80000001`，第 0 条即报错。这一故障改变报告的写回值，未改变实际运算。

本项只验收 R0 参考环境。Xumi 核的实测范围另见 [R2](../../docs/stage-r2.md) 和 [R3](../../docs/stage-r3.md)。R0 未测试全部 RV32I 指令、异常、外设或总线。只取本程序需要的 RVFI 字段，没有进行形式证明、ISA 一致性认证或性能比较。

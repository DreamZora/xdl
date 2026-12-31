# R2 多周期核的验收合同

本套程序只覆盖 LUI、ADDI、ADD、BNE、LW、SW。当前核另有 [R3 基础指令验收](../isa/README.md)。自 R3 起，未支持的指令反例使用 FENCE.I，原 JAL 已转入正常回归。固定小端、四字节对齐、32 个寄存器和复位地址 `0x80000000`。同一颗核换两份 4 KiB 镜像，按提交序号对照，外部环境在退出写的**提交沿**停机。处理器不识别程序、退出地址或预期结果。

- [R0 求和](../sum.S)使用同一份[已链接机器字](../contract.py)和[外部参考记录](../../../docs/measurements/rv32-r0.json)。22 条提交，五次循环，数据口依次写 15、读 15、写退出字 1。
- [第二程序](variants.py)共 12 条提交。覆盖高寄存器、写 x0、模加回绕、负偏移、加载到 x0 仍应发读、前向分支跳过破坏哨兵的存储。两写两读。预期来自人工列举的路径，独立检查机器字、提交和末态。
- 非法指令、误对齐的跳转目标和字访问均在发出错误请求前停止。取指和数据响应错误停止且无提交。中途复位要取消在途响应，已接受的写不能重复。每种程序至少跑无额外等待和固定种子随机等待，核对整个内存，逐拍检查端口。

## 时序和失败判据

单时钟上升沿，`rst` 高有效同步复位。遵循[单笔本地端点](../../local_bus/README.md)的分离握手。复位沿不交付，复位后从头取指。`req_valid & req_ready` 接受一次请求，`rsp_valid & rsp_ready` 完成一次。取指和数据共用接口，`fetch` 区分。阻塞期间保持请求，写仅在接受沿生效，响应最快在下一沿完成。响应无效时数据可以任意变动。

取指请求、取指响应、译码、执行各一拍，访存指令另有数据请求与响应，最后一拍写回。`retire` 有效时采样指令、当前与下一 PC、有效寄存器写和数据访存。序号由观察者从零递增。有效载荷只在相应通道有效时有含义，本例另将空闲字段清零以方便波形检查。错误码 `fault` 为 1 不支持，2 目标未对齐，3 字地址未对齐，4 取指失败，5 数据失败。错误时保留 PC 和指令，取指失败时指令为零。直到复位不再发请求或提交。

首拍复位，第 2 拍接受首个取指，无等待时第 5 拍沿后应看到首条写回。篡改写回数据最低位须在该拍报 `rd_data`。第 96 拍首次接受存储，响应期间重复请求须在该拍沿后报 `req_valid`。逐拍比较沿前与沿后，仅跳过首次复位前未知状态。末态一致也不能放过重复请求或丢失提交。

## 复测入口

从仓库根执行。输入单测只需 Python 3.10+，完整回放需要当前构建的 Xumi、Icarus 和 Yosys。外部参考工具与固定版本见 [R0](../README.md)。

```sh
python3 -m unittest discover -s experiments/rv32 -t .
cargo build --release --locked
python3 -m experiments.rv32.core --compiler target/release/xumi --json target/r2.json
```

默认使用已核对的装载字节，在本地跑解释器、两种 RTL 和两份综合网表。运行器用 POSIX 计时器限制交互时间。完整复测在 Linux 进行，需 LLVM 21、`llvm-config` 和 [R0](../README.md) 的固定工具。以下假定 `PICO` 指向指定修订，`sail_riscv_sim` 及 `ld.lld-21` 已在 PATH。

```sh
set -e
out=$(mktemp -d)
cargo build --release --locked
cp target/release/xumi "$out/default"
cargo build --release --locked --features llvm-orc
cp target/release/xumi "$out/jit"
python3 -m experiments.rv32 --pico "$PICO" --keep "$out/r0" --json "$out/r0.json"
python3 -m experiments.rv32.core.references --pico "$PICO"
python3 -m experiments.rv32.core --compiler "$out/default" --orc "$out/jit" \
  --elf "$out/r0/sum.elf" --swaps --json "$out/r2.json"
cmp docs/measurements/rv32-r2-on-r3.json "$out/r2.json"
```

- `--elf` 仅接受 R0 固定 ELF，重新用 `llvm-objcopy` 提取镜像，比较摘要和完整字节。[第二程序的外部复测](references.py)会在临时目录再次运行 R0，检查工具及配置，再链接第二组机器字。Sail 额外执行一条自循环验证最后的下一 PC，PicoRV32 测试台仅调整停止 PC。
- [交互重放](live.py)通过 `--sim -` 仅发送输入。CPU 的输出只依赖状态，上拍沿后请求正是当前沿前请求。[存储模型](oracle.py)用实际请求更新字节数组，返回下一次采样的就绪和响应。无效响应期间改变读数据与错误位。比较器另按指令路径展开每拍预期，重建实际提交，核对完整 4 KiB 和请求顺序。每组至多 512 拍。
- [RTL 回放](rtl.py)使用预先展开的同组输入和沿前、沿后观察值。两种语言分别独立解析、检查模块源码位置、层次和端口，再用 Icarus 运行。各自经过 Yosys `synth -flatten -noabc`、环路和锁存检查后重放。检查全部端口，任何多出或缺失的请求都会失败。
- `--orc` 指定支持 LLVM 的程序并显式选择 ORC，校验回报的引擎。`--swaps` 启用[常驻会话换程序](session.py)。报告内 `stalls` 是请求和响应两个方向的等待拍数，`data` 各项依次为操作、字节地址、传输字和错误标记，错误读的数据无架构含义。换构建时二进制摘要和工具版本可能不同，需先核对差异来源。

[R2 原始结果](../../../docs/stage-r2.md)记录六条指令初版。上述命令核对[当前核的 R2 回归](../../../docs/measurements/rv32-r2-on-r3.json)。

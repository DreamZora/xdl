# R3 基础指令验收合同

按 [RV32I 2.1](https://docs.riscv.org/reference/isa/v20260120/unpriv/rv32.html) 逐指令比较。沿用 [R2](../core/README.md) 的单发射、多周期、独占访存和上升沿提交约定。首版地址空间为 `0x80000000` 起的 4 KiB 小端 RAM，复位从首字节取指，整数寄存器清零。只允许 32 位指令。数据以字节寻址，按访问宽度自然对齐。无缓存、预取、写缓冲或未完成的前序访存，因此 FENCE 可等待到正常提交，保留字段不改变行为。

| 族 | 应覆盖的行为 |
| --- | --- |
| U 型与控制流 | LUI、AUIPC、JAL、JALR、BEQ、BNE、BLT、BGE、BLTU、BGEU。跳转写 PC+4，JALR 加法后清最低位，先读旧 rs1。未跳转时不检查潜在目标 |
| 访存 | LB、LH、LW、LBU、LHU、SB、SH、SW。地址保留低两位，读写掩码选中所在的整字通道。提交时内存数据只含有效通道，寄存器写回另作扩展。加载至 x0 仍执行访存 |
| 立即数和寄存器 | ADDI、SLTI、SLTIU、XORI、ORI、ANDI、SLLI、SRLI、SRAI，ADD、SUB、SLL、SLT、SLTU、XOR、SRL、SRA、OR、AND。按模 2³² 运算，移位量取低五位，SLTIU 先符号扩展立即数 |
| 同步与环境 | FENCE 正常提交。ECALL、EBREAK 在外部执行环境分别停机并报告 6、7，保留 PC 和指令，不计正常提交 |

错误沿用 R2 的 1～5 号本地停止码。非法编码、M、压缩、CSR 和 FENCE.I 均归 1。实际选中的未对齐指令地址为 2，数据地址未对齐为 3，两者在错误访问前停止。取指与访存越界分别经错误响应报告 4、5，错误存储不能改变 RAM。这里没有特权级、CSR 或陷阱返回。恢复依靠复位。

## 判据和复测

1. 保留 R2 两个程序和复位、等待、故障用例。将旧的 JAL 未支持反例换成 FENCE.I。双引擎、双 RTL 均需先通过 R2 的首错注入。
2. 新增覆盖汇编、无运行库 C 和三个固定种子的汇编流。`_start` 与复位地址相同，数据从偏移 `0x800` 起。最后写 1 到偏移 `0xf00` 并在提交后停止，末尾自循环不计入提交。比较每条提交与每次访存、保护字及完整内存。成功路径须实际提交 38 种，ECALL 和 EBREAK 由单独停止用例观察。发生跳过、超时或参考分歧须单列。
3. 先比较独立架构模型、Sail 和 PicoRV32 的共同范围。外部工具配置沿用 [R0](../README.md)。用解释器和显式 ORC 驱动实际存储，再向双 RTL 及两份综合后网表重放同组向量。每组从复位开始，比较沿前与沿后。定向注入 JALR 低位清除错误和窄读取扩展错误，须定位到首个偏差。
4. 从根目录运行 `python3 -m unittest discover -s experiments/rv32 -t .`。日常回归入口为 `python3 -m experiments.rv32.core --compiler target/release/xumi`。新程序入口为 `python3 -m experiments.rv32.isa --compiler target/release/xumi --pico "$PICO"`，完整验收另加 `--orc "$jit"`。

## 从仓库根复测

使用 Linux、Python 3.10+、Icarus 12.0、Yosys 0.52 和 LLVM 21.1.8 的 `clang`、`ld.lld-21`、`llvm-objcopy`、`llvm-readelf`、`llvm-nm`、`llvm-objdump`。如链接器名不同，可传 `--linker ld.lld`。固件通过独立链接脚本构建，Xumi 默认编译器本身无需 LLVM。交互回放使用 POSIX 计时器。各程序从复位开始，最多 2,048 次参考取指、8,192 个 Xumi 样本。外部工具失败、超时或超出上限都会中止。

日常开发可以跳过外部参考，只跑独立 Python 模型、解释器、两种 RTL 和两份网表。需要上述固件工具链。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/rv32 -t .
python3 -m experiments.rv32.isa --compiler target/release/xumi --local --json target/r3-local.json
```

完整验收还需要 `llvm-config`、LLVM 21 共享库和 [R0 固定的参考工具](../README.md)。将 `PICO` 设为相应 PicoRV32 目录，将 `sail_riscv_sim` 加入 PATH。下列比较适用于同版本工具和相同构建，版本或二进制摘要不同需要单独检查原因。

```sh
set -e
out=$(mktemp -d)
cargo build --release --locked
cp target/release/xumi "$out/default"
cargo build --release --locked --features llvm-orc
cp target/release/xumi "$out/jit"
python3 -m experiments.rv32 --pico "$PICO" --keep "$out/r0" --json "$out/r0.json"
python3 -m experiments.rv32.core --compiler "$out/default" --orc "$out/jit" \
  --elf "$out/r0/sum.elf" --swaps --json "$out/legacy.json"
cmp docs/measurements/rv32-r2-on-r3.json "$out/legacy.json"
python3 -m experiments.rv32.isa --compiler "$out/default" --orc "$out/jit" \
  --pico "$PICO" --keep "$out/run" --json "$out/result.json"
cmp docs/measurements/rv32-r3.json "$out/result.json"
```

`--keep` 接受一个新目录。每份固件保留 ELF、反汇编、镜像、逐指令参考提交和外部轨迹。根目录 `vectors.jsonl` 可重放全部样本，`artifacts/` 保存两种通过验收的 RTL 和各自的通用网表。只用 Xumi 工具可在保留目录中单独重放。

```sh
(cd "$out/run" && "$out/default" Core32.xum --lib Decode32.xum --lib Imm32.xum \
  --lib RegFile.xum --lib Alu32.xum --lib Lane32.xum --sim vectors.jsonl >observed.jsonl)
tail -1 "$out/run/observed.jsonl"
```

[阶段报告](../../../docs/stage-r3.md)说明计数口径和未覆盖项。`--local` 与 `--pico` 必选其一，省略 `--orc` 时报告仅列实际运行的解释器。

# 83　第二候选的独立重建与短测

**Linux x86-64 的两次构建产生相同的完整归档。** 候选源为 `4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11`。每个目录各有干净的完整检出、单独的 Cargo 产物、静态交付程序、动态默认程序和 LLVM ORC 程序。仅静态程序随包。原始[双份回执](../experiments/stage83build/rc2/results.json)还记录库文件清单、锁、三份程序、两层包和短测报告的摘要。

| 对象 | 两次独立构建均得到的 SHA-256 |
| --- | --- |
| xdl-linux-x86_64.tar.gz | `ba97041182bf5eb2cf66bbdc23b7fb7039232237729225bb04fae39a0a318641` |
| 解包后的 xdl | `d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168` |
| 默认动态程序 | `5634fb9161176bcf95a9c45fca8aa7fd021a7d867f8fd2afb54bed45ebe3527c` |
| 动态 ORC 程序 | `7524e2f6fa36f87538aa34ccce0aa5fa418dfff8ecd93f3c1d802d05d2bf9e7b` |
| F45 报告 | `9c4455f07c3391a3f1533c7e78ed55a01adc904e9e2b0fcc9353ee51f229e8da` |

构建与核验使用 rustc 和 Cargo 1.99.0、Python 3.14.4、LLVM 21.1.8、Yosys 0.52 与 Icarus 12.0。默认特性为 local-types、word-ops、full-product、native、reset-budgets。两处 [124 文件的外包](../experiments/stage83build/rc2/release.json)与安装内容一致。相对 RC1 改动了程序、XMaskMerge、内外清单及四份说明。包中 stdlib 目录保留 69 个文件，公共目录核对 14 组、45 项签名涉及的 63 个文件。请先读[升级说明](../experiments/stage83build/CHANGES.md)、[支持表](../experiments/stage83build/SUPPORT.md)与[库兼容范围](../experiments/stage83build/LIBRARIES.md)。

## 覆盖和首次失败

- 预检 23 项测试通过，包含 F45 错特性、F50 错版或缺项、重算摘要与 RC1 归档重放。另用留存的两个 RC1 安装目录及预览目录读回历史报告，18 份合并结果与[冻结归档](../experiments/stage77/rc1/unified.json)逐字节相同。这一步未重建旧编译器。
- 每个新包均在两处独立目录[隔离执行](../experiments/stage83build/rc2/isolation.json)各 35 条命令，其中 8 次按预期拒绝。与 RC1 对照，只有版本输出变化。两份 [F45](../experiments/stage83build/rc2/f45.json) 都核对三种构建的 BlockFold、两根同步复位和 65,536 份全积预期，四种输出综合前后各验 65,536 份。用另一目录的回执查出重写清单后的旧静态程序，另外三次[动态程序错配](../experiments/stage83build/rc2/mismatch.log)均获拒。
- 第二个目录短测覆盖 [R7](../experiments/stage83build/rc2/mcu.json) 的三种缓存交接、[N4b](../experiments/stage83build/rc2/npu.json) 轮询 6,937 个样本及 [R8](../experiments/stage83build/rc2/fpga.json) 六组固件。完整系统、六配置与器件另行验证。
- 首次外部汇总报 `ValueError: R7 cache`。原始[短测轨迹](../experiments/stage83build/rc2/short.json)与 RC1 仅有 `tools.xdl_sha256` 不同，两者的检查摘要分别起始于 `cd23f4ed` 和 `591edd57`。旧汇总错误地要求两个摘要相同。`4151cac5` 改用实际程序身份与独立 R7 参考逐字段比较，再核对原始报告和检查摘要。单测保留错程序和过期摘要，23 项复跑通过。验收脚本和离线重放均重新读取原始结果，未更改候选、激励或运行报告。

## 复核

从含 `4151cac5` 的验收工具检出按[双目录入口](../experiments/stage83build/README.md)执行，构建时仍传入上表对应的候选修订。只读归档可运行下列命令，核验双份回执、程序错配、F45、隔离及短测覆盖。归档检查不执行本机程序。此层通过仅说明重建和短测成立，完整候选按[验收单](release-checklist.md#83-第二候选的增量验收)逐项签收。

```sh
python3 -m experiments.stage83build.archive experiments/stage83build/rc2
sha256sum experiments/stage83build/rc2/results.json
```

双份回执文件 SHA-256 为 `44be7714d75970fc2aff862ad1c025e423e804c3cab301c94e29ad1f4c8e0588`。未建标签或对外分发二进制。

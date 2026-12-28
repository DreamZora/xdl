# 选择与译码的下一版直接实现

**生成目录已更新。** [修复第二个导出键](catalog/README.md)后，可单独使用 `std.coding` 或 `native.coding`。下文的历史实验原样复算，旧目录不会自动更新。已有旧目录时请向另一个空路径生成。

[现有四轮](../stage80select/README.md)的试验库额外包了一层模块，需要改导入、额外根和锁。新实验先由独立作者在 `80c08d99` 登记两项组件的保留任务，清单摘要 `9541fbd89387bcebcdd385f7efd5a73e47b96671e3b2a020e78f5d3395f6ac98`。登记与候选冻结之间不读题。保留工程只用冻结实现，任何因题调整仍按[四轮规则](../../docs/circuit-validation.md#四轮验证与收录条件)判失败。

本轮在 RC2 的独立库副本内用普通 XDL 修改两个 `valid` 驱动，保留原有数据电路和公开键，直接实例化一个共享的私有模块。对比上一版的包裹层，检查不需要额外目录、不会隐藏原有八个公开入口、不引入新语言机制。原编译器和标准库目录不得改写。只能显式换根使用，不与原根并列。

- 第一轮重新运行[全部参数档](../stage80select/library/README.md)，核对原始输入、已知值、所有三值下标及非法编码。不得额外丢失可确定位。保留两项 ORC 范围拒绝、五个参数拒绝、四例注错恢复和私有成员拒绝。86 个硬件档四种格式综合前后均须行为一致且无状态，公开记录任何组合成本增加。
- 对照原调用、未更改接口和现有 14 组的身份。分别复查直接实现的跨工程使用、原锁拒绝和显式切回、预先封存的保留任务及独立修改。独立复用旧答卷只能算重放。新实现冻结后才允许打开保留任务。此阶段不改变 RC2 包内容、标准库正式合同或物理时序覆盖。

## 使用和复测

从仓库根运行。只用 Python 3.11+ 标准库就能准备一次独立库目录。以当前仓库的 `stdlib` 或明确提供的 RC2 库根作为 `--base`。核对[固定目录清单](base.json)中 68 个 XDL 文件的内容。输出使用新目录，已有目录不更新。之后直接使用 XDL 的库根参数。没有自动搜索、预处理或运行时 Python 依赖。

```sh
python3 -m experiments.stage80direct.prepare --out target/stdlib-direct
target/release/xdl experiments/stage80select/ColdDecode.xdl \
  --library-root target/stdlib-direct -P N=3 \
  --events experiments/stage80direct/invalid.jsonl --known-bits
```

[三行输入](invalid.jsonl)让寄存器保持未知。三路译码的下标依次为低位未知的 0、低位未知的 2 和已知的 3。检查 valid 的 `(known,value)`，直接版依次为 `(1,1)`、`(0,0)`、`(1,0)`。将根改为 `stdlib` 后第一项为 `(0,0)`。这是一个供人阅读的示例，CLI 的 `checked` 是 0。逐位机器核验在下列完整复测中进行。

从仓库根实跑，需与[首轮](../stage80select/README.md#从仓库根复核)相同的 RC2 静态程序、ORC、Icarus 和 Yosys，输出指定新文件。四路硬件、历史错例与全量轨迹的复算不需要修改实际工程。

```sh
python3 -m unittest experiments.stage80direct.test_direct
build=target/p83build/one
python3 -m experiments.stage80direct.run --compiler "$build/dist/kit/xdl" \
  --orc "$build/jit/release/xdl" --jobs 4 --out target/80direct-new.json.gz
cmp target/80direct-new.json.gz experiments/stage80direct/results.json.gz
```

[直接接入结论](../../docs/stage-80direct.md)、[调用与迁移](projects/README.md)、[独立修改](edits/README.md)分开报告。原始测量只针对对应的版本。

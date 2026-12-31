# 46i　同步掩码读写与非等长两段译码

## 验证前约定

用逻辑库 `std.memory` 封装已有同步高有效复位、上升沿一读一写 RAM，不加镜像、有效位、旁路寄存器或第二个读口。`XMaskedReadOld` 同址取旧字，`XMaskedReadNew` 同址取掩码合并值，均保留未写位未知、关读保持、复位禁止写入并保留数组。`XBankSplit` 仅负责把地址和使能译成连续两段的各自访问使能与局部行，不带存储、不增加地址宽度，不预设两段等长。读出选择要由使用者和同步读对齐。

- 行延迟抽头 `LineTap`，8 位，列分 5+2，更新本列时读取以前的样本。路由配置查询 `RouteLookup`，12 位，固定入口和普通表分 1+4，独立更新与查询，同址返回新值。显式分组版本与库调用版均按独立扁平数组逐位对照，核对各银行首尾、非法地址、异址、同址、停顿、复位、部分写和完整扫描。
- 先核对解释器事件与已知位，再核对 SV、V、字级与门级 RTLIL 的综合前后结果。区分四态精确匹配与已知位一致，不把未初始化位当零。检查实际实例、源摘要、时钟、读写口、写掩码、存储与逻辑成本，不把银行分区误算为隐式复制。若工具变换改变未知位，报告首差与范围。
- 分别注入同址策略错误、边界译码错误和错误掩码，固定首差。非法宽度、端口和参数也要实际拒绝。该试用只覆盖显式两段选择，不定义一般多银行接口、总线或器件 RAM。

## 从仓库根复测

[现行示例](../../examples/stage46i/README.md)直接声明 RAM，不再导入旧库。以下复验历史库的层次、端口和故障，[46i 与 70 的调用方](__init__.py)和相应库均从 [1.0.0 修订](../legacy_release.py)提取，需保留 Git 历史。离线测试使用 Python 3.10+；完整回放另需 Yosys 和 Icarus。

```sh
python3 -m unittest discover -s experiments/stage46i -t .
cargo build --locked --release --bin xumi
python3 -m experiments.stage46i --compiler target/release/xumi --jobs 2 \
  --json target/stage46i.json
```

试验会在隔离目录内切换[首版译码](reference/XBankSplit.xum)、库实现与[显式写法](reference/)，并执行故障还原。复现[历史归档](results.json)时使用对应版本的工具并加 `--compare`，编译器摘要变化单列。只在复验当时尚不支持 RAM 的 ORC 构建时增加 `--orc "$jit"`。

[判据与覆盖](oracle.py) · [源映射与拒绝](project.py) · [四格式与端口](hardware.py) · [完整报告](../../docs/stage-46i.md)

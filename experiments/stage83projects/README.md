# 第二候选的工程、诊断和物理观测

用[双目录重建](../stage83build/README.md)的同一份解包程序与对应 ORC，在 one/tree 的干净检出执行。需要完整历史和 [82 的工具环境](../stage82audit/README.md)，包括 LLVM、Yosys、Icarus、IceStorm、nextpnr、OpenSTA、三角 Liberty 和指定 OpenROAD 工具包。全部路径使用绝对路径，指定全新的输出目录。与计时分开执行。

```sh
cd "$build/one/tree"
python3 -m experiments.stage83projects --build "$build" --rc1 "$rc1" \
    --libs "$XDL_LIBERTY" --bundle "$bundle" --out "$new"
```

- 比较旧版与第二候选的[两次作者首错](../../docs/stage-82patch.md)，保留原始源码摘要和完整诊断。另用两个静态包重放[映射差分](../stage83edge/README.md)的全部 176 条核验和 16 个文件。
- 重跑[六组工程](../stage82/README.md)与[三组物理检查](../stage82audit/README.md)。查重建的逐项观测、工具与库身份。HX1K 另查每份真实布局的全局时钟估计和故意收紧的反例。SG13G2 保留三角结果、反标前后和工具跳过的规则。
- 源码检出的 Python 工具使用同修订的解包程序。交付包不含编辑器。工具层的 F51 新旧版本交叉由[迁移组](../stage83mig/README.md)另验。
- 原始命令输出与布局留在本地。压缩记录保存六份工程结果、三份物理报告、全局时钟判断和兼容性对照。无实板要求，缺失的时序分析仍标为缺失。

# 第 78 阶段交付矩阵复核

F50 影响的是[联合报告入口](../experiments/stage77/rc.py)。[第 77 阶段矩阵生成器](../experiments/stage77matrix/__main__.py)已经按程序、日志和实际用例检查过 RC1。旧汇总器只取部分字段，导致二次使用报告时可能漏识别缺项。原归档未被改动。

## 首次失败

在 `d4eab8c4` 的 [22 组矩阵变异](../experiments/stage77/test_rc.py)中，旧 `check_matrix` 只拒绝了错误修订和错误版本，另 20 组误接受。其中包括删除补测清单、别名换成九个零次记录、清空乘法结果、锁摘要清零、全量验收只留 1 次、清空 Python 分组和换错 ORC 程序。变异逐例作用于内存中的副本。这里记录的是单独的矩阵检查结果。其他合并步骤有机会发现其中部分错误，例如标准库报告还核对了 ORC 摘要。

## 现在怎样核对

`3e1275ab` 和 `811c5bcc` 让[矩阵核对](../experiments/stage77/matrix.py)接收参与本次合并的 F45 原始字节。先核对摘要，再交叉检查修订、版本、锁、内包和三份程序、三路全积观测及四种输出的综合前后覆盖。短测不能代替全量 F45。

- 已归档的 RC1 以[原联合报告](../experiments/stage77/rc1/unified.json)中的独立摘要核对[矩阵](../experiments/stage77matrix/results.json)和 [F45](../experiments/stage77/rc1/f45.json)。逐项核对别名、配置、补测名称、乘法输入与轨迹、Python 清单和各组数量，最后要求与已公布矩阵一致。无需 Git 历史。
- 新候选从候选提交读取 Cargo 特性、锁、Python 模块清单和两份乘法源文件。原有通过数是最低覆盖要求，新增测试可以增加计数。两份 Python 运行各组均须实际执行，合计与分组都要一致。若有意减少覆盖、改变测试输入或修改报告格式，应先评审判据。测试中模拟了后继版增加测试的情形，未将其计作 RC2 验收。

## 复测

22 组矩阵变异现在全部拒绝。另查两份 Python 清单同时出错，以及重算摘要后仍存在锁不符、程序不符、样本不足、遗漏一路输出或标记短测的 F45。用 `git archive` 导出 `experiments` 后，清空工具搜索路径，7 项联合报告测试通过。加上 `docs` 后，两个模块共 11 项通过。另从 `ef9672ee` 的 Git 对象复核 9 个别名、644 个模块、锁与乘法源码摘要，和历史记录一致。

```sh
python3 -m unittest experiments.stage77.test_rc experiments.stage77.test_check
out=$(mktemp)
python3 -m experiments.stage77.rc "$work/rc" "$work/rc2" "$work/preview" \
    "$matrix/results.json" > "$out"
cmp "$out" experiments/stage77/rc1/unified.json
```

第二条命令使用[原交付流程](../experiments/stage77/README.md)留存的两份 RC 目录、预览版和独立矩阵。重验输出与仓库归档和原交付目录中的联合报告逐字节一致，SHA-256 为 `8a0fb48834cbc2db67c6e2b4f25da9318e041e92b44412c1636d24c209f7501c`。本次检查报告与现有交付物，未重建编译器或重跑全仓矩阵。新候选仍须先运行[完整矩阵](stage-77matrix.md)。

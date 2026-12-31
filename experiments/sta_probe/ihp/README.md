# 同一条路径在三个 SG13G2 工艺角下的裕量

[网表](buffer_pair.v)串联两级 `sg13g2_buf_1`，只更换 [IHP 开源 PDK](https://github.com/IHP-GmbH/IHP-Open-PDK) 的标准单元 Liberty 模型。[约束](timing.tcl)使用周期 0.7 ns 的虚拟时钟，输入转换时间 0.1 ns，输出负载 0.05 pF。输入和输出延迟最小各为 0，最大各为 0.2 ns，留给路径的最大延迟为 0.3 ns。

| 原始 Liberty | 电压、温度 | min 裕量 ns | max 裕量 ns | max 结果 |
| --- | --- | ---: | ---: | --- |
| [快角](https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2/libs.ref/sg13g2_stdcell/lib/sg13g2_stdcell_fast_1p32V_m40C.lib) | 1.32 V、−40 °C | +0.18354 | +0.10254 | 满足 |
| [典型角](https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2/libs.ref/sg13g2_stdcell/lib/sg13g2_stdcell_typ_1p20V_25C.lib) | 1.20 V、25 °C | +0.26799 | +0.00601 | 满足 |
| [慢角](https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2/libs.ref/sg13g2_stdcell/lib/sg13g2_stdcell_slow_1p08V_125C.lib) | 1.08 V、125 °C | +0.41389 | −0.14624 | 违例 |

三次进程都返回 0。典型角尚余 6.01 ps，慢角已经违例。Xumi 的时序报告应列出预期角、实际运行角和每个角的最小与最大检查，缓存键包含库内容和约束。这里逐角运行 OpenSTA，使用手写组合网表和假定的接口预算，没有实际布局布线、提取寄生或板级测量，无法由此推断芯片可用频率。

## 复现

从仓库根运行，需要 Bash、curl、Python 3.10+ 和 PATH 中的 `sta`。本机使用 Ubuntu x86-64、Python 3.14.4、OpenSTA 2.0.17（`opensta` 包 `0~20191111gitc018cb2+dfsg-1.1`）。[检查脚本](check.py)针对该版本的报告格式和五位小数。已有三个原始文件时直接将所在目录传给脚本即可。

```bash
sta -version
libs=$(mktemp -d)
rev=e73adb4045731ddec21634146d536380057f6a26
base="https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/$rev/ihp-sg13g2/libs.ref/sg13g2_stdcell/lib"
for corner in fast_1p32V_m40C typ_1p20V_25C slow_1p08V_125C; do
    name="sg13g2_stdcell_$corner.lib"
    curl -fSL "$base/$name" -o "$libs/$name"
done
python3 experiments/sta_probe/ihp/check.py "$libs"
```

每份库先核对 SHA-256，再运行独立的分析进程，检查起止端口、时钟组、min/max 两条报告、裕量和违例标志。脚本成功表示复现了表中全部结果，包括慢角违例。本地另将快角文件替换为典型角文件、将临时副本的周期改为 0.8 ns，两项均按预期被拒绝。参见[约束遗漏与假路径反例](../README.md)。

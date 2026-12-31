# 把部分未知的项送过宽度转换器

在仓库根，给 `x` 指定带 LLVM ORC 的 `xumi`。这条短例只需要程序和显式源码根：

```sh
d=experiments/stage148flow
"$x" "$d/unknown/ram_lanes.xum" --library-root "$d/lib" \
  --events "$d/unknown/stall.jsonl" --known-bits --engine orc
```

[两行 RAM](ram_lanes.xum)用位掩码只写部分位。地址 0 变为 `1001x1x1`，地址 1 变为 `1100xxxx`。先送地址 1 的高项，再送地址 0 的两项。第 10 个事件，`items` 为 `1001x1x11100`，对应 `known=3935`、`value=2396`。当输出受阻时，第 12 个事件把底层 RAM 补写为 `10011111`，已经锁入的组仍保持两位未知。

完整复核用 `python3 -m experiments.stage148flow.unknown "$x"`，另需宿主 Python 3.10+、Yosys、Icarus 和 vvp。正式收录后可加 `--library-root stdlib` 改用正式根。用同一份预期检查 34 个事件，首次同步复位前全部输出未知，复位后无效项置零。输入无效时，数据、掩码和尾标本身可含未知位。此例另有空结束拍、高低项挪位、在途末项换入和复位取消。

[检查器](__main__.py)直接列出按项交付时应看到的位串。数值和已知位逐项对照，不能只查整口是否为 `null`。将 `keep` 错接为全选时，解释器与 ORC 应在第 10 个事件报告 `tail` 应为 1、实际为 0，只交付 9 个事件。修复后再核两种原生引擎，以及独立解析的双 RTL 和两级 RTLIL 综合前后回放。这里的未知位来自数字模型的未初始化 RAM，实际器件上电行为须另行核对。

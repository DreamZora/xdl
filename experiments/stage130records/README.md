# 字段与枚举表：无 Python 的原生入口

[使用示例](../../docs/stage-130-records.md)只需 `xumi` 和输入文件。[字段表](fields.json)包括带符号的双路采样和 ROM 的一字节接口。[连接计划](display.json)与[接线预期](display.intent.json)分开，模板读取[原 ROM](../../examples/storage/rom.xum)和显式绑定的[源码库](lib/demo/words.xum)。

## 从仓库根运行验收

```sh
cargo test --locked --test native_records --test native_enums --test wiring_cli
cargo build --release --locked
python3 -m experiments.stage130records target/release/xumi
```

最后一条命令用 Linux x86-64、Python 3.11+ 和 Bubblewrap 在宿主编排。沿用[隔离入口](../iteration/standalone.py)清空环境、断网，只读挂载指定程序、基础运行库和临时输入目录。宿主复制原始输入，写回程序生成的 Xumi 和映射，再用同一程序直接检查、输出、仿真。进程内没有 Python、源码仓库或 `xumi_tools`。

- [打包和解包](../stage12d/layouts.py)分别核对不同的输入字。新增的[采样向量](pair.jsonl)同时区分 `sint[3]`、`bit` 和 `uint[1]`。故意让最高位重叠，确认拒绝后恢复。
- [三个调用者](../stage21/cases.py)沿用独立引脚规格和逐拍预期。先检查手写版，再生成、改坏同宽输入、检查失败并恢复。逐个输入查源位置，并比较关闭源码注释后的四种输出。显示例另查缺库、缺镜像及五次读数。
- [音频与队列](../stage47c/oracles.py)按独立真值表和调用者状态核验两种模式。由 `netmap` 追到普通成员或折叠后的来源。核对重码、过期源码、改写映射和只改声明空白，修复后重新检查。

成功时打印每项通过的采样数、匹配的输出格式和 ROM 读数。失败时保留实际命令与首个差异。

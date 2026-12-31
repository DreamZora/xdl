# 按事务复查一份寄存器表

生成和软件用法见[寄存器表指南](../../docs/stage-123.md)。从仓库根运行，需 Python 3.11+、构建好的 `xumi`、GCC/G++、Rust、Icarus 和 Yosys；本次使用开发基线 `90e451d3`。

```sh
set -e
d=$(mktemp -d)
compiler=target/release/xumi
python3 -m unittest experiments.stage123.test_regmap
python3 -m experiments.stage123 --compiler "$compiler" > "$d/direct.json"
cmp experiments/stage123/results.json "$d/direct.json"
python3 -m experiments.stage123.host --compiler "$compiler" > "$d/host.json"
cmp experiments/stage123/host/results.json "$d/host.json"
python3 -m experiments.stage123.bus --compiler "$compiler" > "$d/bus.json"
cmp experiments/stage123/bus/results.json "$d/bus.json"
```

[采集器参考](__main__.py)不读取 TOML 的地址、权限或复位值，直接维护四个独立字节、一个溢出标志和触发集合。先分别运行 [panel](panel.toml) 与 [capture](capture.toml) 的生成向量，再用 179 拍独立输入比对采集器的沿前和沿后；[结果](results.json)逐种记录综合成本。生成向量只用于快速试用，不作为独立结论。

[主机](host/README.md)和[两条总线](bus/README.md)使用同一份 panel 描述。主机按机器程序实际访问检查地址和数据，协议消费者另核对底层读写、副作用和等待。查看这两份报告时不要把桥上游和下游的同一笔交易相加。

[第三、四轮](hold/README.md)另用未参与生成器设计的仪表和两份独立修改题。保留原稿、软硬件对照和读写结构拆分，不把另外生成的 JSONL 当作迁移评判依据。

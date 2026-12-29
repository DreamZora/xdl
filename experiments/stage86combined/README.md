# 常驻编辑和网表核验联合试用

从 `4332b874` 同一份源码依次应用 [88d](../stage88generate/)、[88e](../stage88verify/)、[88f](../stage88guard/) 与 [86f](../stage86first/) 的变更，重建单一静态程序。各部分的源码和合并后的完整源码、可执行文件都要核对摘要。不从各自独立的性能结果推算联合版速度与峰值。没有替换默认构建或发行包。

## 从仓库根试用

与 [86e 的构建环境](../stage86session/README.md#从仓库根构建) 相同，使用 Linux x86-64、Rust 1.99、Python 3.14、离线依赖、完整 Git 历史和新目录。

```sh
python3 -m experiments.stage86combined.build target/combined
trial=target/combined/target/x86_64-unknown-linux-gnu/release/xdl
"$trial" --session-v1 <<'EOF'
{"version":1,"top":"examples/blink/next.xdl","params":{"CLK_HZ":18,"BLINK_HZ":3},"sim":"examples/blink/short.jsonl"}
{"version":1,"top":"examples/blink/next.xdl","params":{"CLK_HZ":18,"BLINK_HZ":3},"sim":"examples/blink/short.jsonl"}
EOF
"$trial" examples/blink/next.xdl --emit netmap -o target/combined/blink.json
"$trial" examples/blink/next.xdl --verify-map target/combined/blink.json
```

## 验收范围

按[前次联合检查](../stage86joint/README.md)核对 96 步跨快照与错误恢复、R6c 和 N4b 的逐次编辑、SerialPort 的 10 步修改与撤销、三种编辑器模式和四种输出综合前后行为。核对程序切换时各单元的缓存键及锁，按原回放逐项检查。需 RC2 实包、Icarus 和 Yosys。旧两份联合结果仍独立复核。

```sh
python3 -m experiments.stage86combined --work target/combined \
  --compiler target/p83build/one/dist/kit/xdl --out target/combined-check.json.gz
cmp target/combined-check.json.gz experiments/stage86combined/results.json.gz
python3 -m experiments.stage86combined
```

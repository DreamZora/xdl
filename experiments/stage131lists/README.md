# 用配置表生成接线和优先树

这两个组合电路各有十位输入。把顶层和对应的叶模块交给单个 `xumi` 即可编译、仿真，无需生成脚本或额外库。从仓库根运行：

```sh
x=target/release/xumi
p=experiments/stage131lists
"$x" "$p/samples.xum" --lib "$p/extend.xum" --sim - <<'JSON'
{"inputs":{"raw":1},"expect":{"result":8}}
{"inputs":{"raw":512},"expect":{"result":6}}
JSON
"$x" "$p/events.xum" --lib "$p/prefer.xum" --sim - <<'JSON'
{"inputs":{"codes":6},"expect":{"selected":2}}
{"inputs":{"codes":54},"expect":{"selected":3}}
JSON
"$x" "$p/events.xum" --lib "$p/prefer.xum" --emit sv
```

- [采样接线](samples.xum)：输入从低到高是 12 号的 3 位、4 号的 5 位、16 号的 2 位。输出按 16、12、4 的顺序排列，各[复制一位符号](extend.xum)。将整行配置改成 `[{id=16, width=2}, {id=4, width=4}, {id=12, width=4}]`，输出仍是 13 位，实例名仍由通道号确定。[并行列表](explicit/samples.xum)需同时改动通道宽度与读取次序。
- [事件选择](events.xum)：输入从低到高为 0～4 号事件，每个两位，0 表示空闲。按 2、0、3、1、4 的优先序取首个非零码。把节点 6 改为 `{id=6, left=7, right=0}`，节点 8 改为 `{id=8, left=6, right=2}`，优先序变成 3、1、4、0、2。仍用四个[相同的二选一节点](prefer.xum)，最长组合链从 5 级变成 8 级。[并行列表](explicit/events.xum)要按三张表的相同下标找节点、左支与右支。

## 从外部复测

宿主机需要 Linux、Python 3.11+、可运行 `bwrap --unshare-all` 的用户命名空间、Yosys 和 Icarus Verilog。已测 Yosys 0.52、Icarus 12.0。

```sh
cargo test --locked --test const_tables --test const_lists --test packed_width --test static_generate
cargo build --release --locked --bin xumi
python3 -m experiments.stage131lists --compiler target/release/xumi > target/131lists.json
cmp target/131lists.json experiments/stage131lists/results.json
```

[复测程序](__main__.py)用独立的输出位来源和优先序生成真值表，不读 Xumi 推导预期。每个工程分别检查原配置和修改版、并行列表与记录表，共 8 份设计，每份穷举 1,024 个二态输入。隔离进程只挂载候选程序、系统运行库和输入目录，使用 `--session-v1` 核对首编、热复用、修改、非法配置、恢复、合法错序、撤销。比较热编辑与干净构建的轨迹、签名、IR、映射和四种硬件输出。另将第 2 组十位输入写成 1024，核对 `E_VECTOR` 同时定位端口和向量行、只返回首组轨迹，修正后再查全量结果。错误请求检查失败码及首处差异；至少一个请求失败时整段会话应以 1 退出。

硬件检查在宿主机复用[第 121 阶段的回放](../stage121/__main__.py)：两种 RTL 分别检查语法，字级与门级 RTLIL 由 Yosys 写出仿真副本。四种格式各对照层次、端口、综合前后行为，以 `synth -flatten -noabc` 后的单比特单元计数和计级。见[逐项结果](results.json)和[配置表语义](../../docs/stage-131-lists.md)。

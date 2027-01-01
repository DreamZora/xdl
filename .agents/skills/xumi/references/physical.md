# 用外部工具交叉核对硬件

先区分任务：要原生实现，不要把外部工具的位流当成 Xumi 自己生成的结果。要独立对照，在仓库根只读查看显式扩展包：

```sh
xumi physical plan ice40.hx8k:route --extension extensions/ice40/boardless/hx8k \
    --project examples/mapping/xumi.toml --config split \
    --part hx8k --package ct256 --require decoded_replay
```

不传工具时，预期 `status: blocked`、`execution: not_run`；`missing` 含 `tool:yosys`、`input:model`、`input:bench`，不应含 `input:source`。改为 `--package tq144` 会另列 `package:tq144`。不混用工程输入与手工的 `--input source=…`、`--lib`、`--image` 或 `-P`。

按仓库 `experiments/stage175/README.md` 补模型、工具、约束和台架。读 `selected`、`provides` 以及展开的每一步，确认目标与要求一致。只对已获授权的外部工具和输入：

1. `xumi extensions --extension DIR --write-lock LOCK`；原计划加 `--locked LOCK`，应为 `ready`。锁不提供沙箱。
2. 将 `plan` 换成 `crosscheck`，保留全部选项，加 `--trust --out NEW_DIR`。这条路径是外部对照，普通仿真不需要它。
3. 用相同命令加 `--check`，要求 `verified: true`。若拒绝，先查输入、工具、种子和回执是否串用；还原原件再核对，新配置另建目录。

查 `physical.json` 的 `observed`。只看到 `image` 不能宣称位流行为正确，`roundtrip` 相同也只说明逐字节往返。看 `decoded_replay` 是否为 `checked`，再查 `restoration.scope`。HX 的 `configuration` 沿用原布线，不是独立解码。UP5K 不支持这项回放。时序的 `setup_estimate` 不能替代缺弧检查、保持分析或签核。两家器件均按无板卡处理。

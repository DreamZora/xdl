# 隔离复测硬块、直出门图和真实写沿

在仓库根执行。宿主需要 Linux x86-64、Bash、bubblewrap、jq、GNU 常用命令，以及 Yosys 0.52、相邻的 ABC、Icarus 12.0。最后一个参数是该版 Yosys 的数据目录。Icarus 的运行目录取自 `iverilog` 所在目录的 `../lib/x86_64-linux-gnu/ivl`。

```sh
cargo build --release --locked --bin xumi
export XUMI_YOSYS="$(command -v yosys)" XUMI_ABC="$(command -v yosys-abc)"
cargo test --locked --test native_mapping -- --include-ignored
bash experiments/stage135mapping/check.sh target/release/xumi "$XUMI_YOSYS" "$XUMI_ABC" \
  "$(command -v iverilog)" "$(command -v vvp)" "$XUMI_ICE_ROOT/share/yosys"
```

[脚本](check.sh)从原始 Xumi、镜像、目标描述、独立事件表和模型重新开始。隔离环境清空变量、断网，只挂载临时工程、单个 `xumi`、工具和必要运行文件，不挂载仓库或 Python。日常命令见[原生映射](../../docs/stage-135-mapping.md)，不需要启动验收脚本。

- [实例化检查](../../tests/native_mapping.rs)用两份共享特化的补码全积核对来源与硬块数，错误形状、插入命令和越界映射文件在启动工具前拒绝。
- [普通寄存全积](../stage51timing/Product.xum)直接展开后用 147 个 LUT4，无硬乘法。去掉目标的硬乘法开关仍要求该资源时必须拒绝发布，恢复后为一个硬乘法和 32 个触发器。
- [256×16 存储](../stage39b/Manual.xum)初值为地址乘 `0x9e37` 加 `0x5a91` 的低 16 位。第 6 个事件同址更新低字节，结果从 `0xf8c8` 变为 `0xf8fe`；第 8 个事件取消写入仍读到该值。第 10 个事件停读，写入另一个地址的高字节。第 12 个事件的零掩码不应改变任何位。
- [引脚探针](probe.v)独立模拟同一份交付网表，按 RAM 实际写钟采样，按 256×16 模式还原位序和掩码极性。由[原始输入](events.jsonl)独立提取接受事件，延迟固定为一个有效沿。十个沿内接受四次（含一次零掩码），实际三次共 32 位。事件 14 接受的 `0xbeef` 在事件 16 的复位沿落地，取消的是新请求。重复登记这次观测，`xumi replay writes` 必须定位到事件 16 及接受事件 14。
- 改坏事件 6 后先验证凭据失效，再去除凭据检查数字首差。另改映射文件的尾字节，要求 `--check` 指明该文件；恢复后完整重建须与原交付一致。

额外核对相同 RAM 的门级路径时，把[映射命令](../../docs/stage-135-mapping.md#要求硬块并回放)中的 `--require ram` 改为 `--logic`，换一个新目录并去掉回放参数。原合同指定一块 RAM，不能用于这份完全展开的网表。

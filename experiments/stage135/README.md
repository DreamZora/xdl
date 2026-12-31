# 比较两份日志电路的布线结果

从仓库根运行。先按安装位置写一份受信的 `tools.toml`。本机的工具是 Yosys 0.52（含同目录的 yosys-abc）、nextpnr-0.9（编译时 `BUILD_PYTHON=OFF`）、Icarus/vvp 12.0 和 IceStorm 的 icepack、iceunpack。nextpnr 需自己的芯片数据库，Icarus 需配套的 ivl 和 vvp 模块。模型使用 Yosys 原版 `ice40/cells_sim.v`。以下为本地工具目录示例，普通安装可直接填各文件的绝对路径。

```sh
source target/p38/env.sh
work=$(mktemp -d)
cat > "$work/tools.toml" <<EOF
yosys = "$(command -v yosys)"
nextpnr = "$PWD/target/p54dsp/binary/build/nextpnr-ice40"
iverilog = "$(command -v iverilog)"
vvp = "$(command -v vvp)"
pack = "$(command -v icepack)"
unpack = "$(command -v iceunpack)"
model = "$XUMI_ICE_ROOT/share/yosys/ice40/cells_sim.v"
EOF
x=target/release/xumi
for board in hx1k hx8k; do
    t=experiments/stage135/$board.toml
    "$x" physical check "$t" --toolchain "$work/tools.toml"
    "$x" diff experiments/stage112/before/try1.xum experiments/stage112/after/try1.xum \
      --image DATA=experiments/stage36a/data.hex --timing experiments/stage112/ports.xumt \
      --target "$t" --toolchain "$work/tools.toml" --physical-out "$work/$board"
done
```

[17 拍输入](log.jsonl)覆盖复位、初值、同址读旧、停顿、冻结和写入后的读回。替换为工程自己的 JSONL 时，每拍应给全部非时钟输入和沿后 `expect`，从第二拍起还要给沿前 `before`。输入文件相对于所在 TOML 解析；无需 Python。

[HX1K](hx1k.toml) 与 [HX8K](hx8k.toml) 分别指定封装对应的管脚、种子、网表层级和退化阈值。两者复用[目标包](hx.toml)的资源分类、[布线单元端口](origin.toml)和[位流布局](tiles.toml)。每次运行用一个新目录。查看 `comparison.json`，从 `old/41` 或 `new/41` 查原生工具的 `report.json`、`routed.json`、`delay.sdf`、位流 `design.bin`、反解后的 `unpacked.asc` 及回读模型的 `restored.json`、`restored.out`。原生报告按每一对种子计算新减旧，字段及限制见[第 135 阶段](../../docs/stage-135.md)。

## 开发端完整复查

Rust 快测不要求 EDA。随后用宿主 Python 3.11+、Linux x86-64、bubblewrap、ldd 及上面的工具清单跑原始 1,045 拍。隔离脚本按上述 Debian 目录布局挂载外部工具和数据，只在宿主生成独立参考并核对报告。使用动态链接 Python 的 nextpnr 会被明确拒绝。

```sh
cargo test --locked --test physical_diff --test diff_cli --test diff_paths
cargo test --locked --bin xumi commands::physical
python3 -m experiments.stage135.recheck --compiler "$x" --tools "$work/tools.toml" \
    --chipdb "$XUMI_ICE_ROOT/share/nextpnr" --out "$work/isolated"
```

隔离运行的输入在 `isolated/project`，各次实现和归档在 `isolated/runs`。注错使用[原始模型](../../docs/stage-112.md)中 `INIT_A` 的指定初始化语句；更换模型版本后须先核对该语句、布局和独立预期。当前对照锁定目标、布线方法与版本，不跨工具版本沿用时序结论。

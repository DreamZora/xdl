# 在 SV 工程中接收一组快照

[接收器](receiver.sv)对每组的标签和两个读数字节计算校验值。只有 `active & take` 的上升沿才接收；收到 `tail` 的沿后，`pulse` 拉高一拍，`code` 保持到下一次发布或同步高复位。red 取和的低 8 位，blue 取逐位异或。第一组 `21 FE 63` 在第 7 沿才交完，应分别得到 `82` 和 `BC`（十六进制）。

## 交付与接入

从仓库根执行。给接收方三个导出目录和一份 `receiver.sv`。固定版分别导出；可改参版只导出一次。

```sh
set -eu
x=target/release/xumi
d=experiments/stage172/system/receiver
out=$(mktemp -d)
cp "$d/receiver.sv" "$out/"
set -- export "$d/digest.xum" --format sv --example "$d/tb.sv"
"$x" "$@" -P PARITY=false --out "$out/red"
"$x" "$@" -P PARITY=true --out "$out/blue"
"$x" "$@" --parametric --out "$out/ip"
```

接收方只需各包的 `design.sv`、`example.sv` 和公共 `receiver.sv`。在交付根目录执行，四次都应打印 `PASS 17`。固定版的 `BLUE` 只切换测试台预期；可改参版用 `PARAMETRIC` 启用实参覆盖，`BLUE` 同时选择 `PARITY=1`。

```sh
set -eu
sim=$(mktemp -d)
test_ip() {
    pkg=$1; shift
    iverilog -g2012 "$@" -s tb -o "$sim/run" "$pkg/design.sv" receiver.sv "$pkg/example.sv"
    vvp "$sim/run"
}
test_ip red
test_ip blue -DBLUE
test_ip ip -DPARAMETRIC
test_ip ip -DPARAMETRIC -DBLUE
```

## 核对故障和综合结果

[测试台](tb.sv)逐沿检查[预登记结果](plan.md)。把 `.take(take)` 换成 `.take(active)`，第 6 沿受阻的尾字节也会计入；`{pulse,code}` 应为 `000`，实际 red 为 `180`，blue 为 `142`。撤回后重放，两种交付都恢复。若把可改参版的 `PARITY` 直接设为整数 2，Icarus 与 Yosys 都拒绝并定位至 [digest.xum 第 1 行](digest.xum#L1)的布尔声明。

从仓库根运行 [独立复验](check.py)，两个参数是同修订普通版和静态 ORC 版解包程序。宿主需 Python 3.10+、Linux bubblewrap 及[下游隔离环境](../../../stage170/README.md#从两套解包程序复测)使用的 Icarus 12 和 Yosys 0.52 等工具。生成端仅挂载指定程序和输入，接收端无 Xumi、原工程或 Python。

```sh
python3 -B -m experiments.stage172.system.receiver.check "$x" "$jit"
```

修订 `4ead3aeb` 的两种引擎、四种具体输出、两种 SV 交付均按每档 401 拍核对 801 个观察点和 67 组结果。两种交付在综合前后都符合预期。Yosys 展平且不运行 ABC 时，固定与可改参 SV 都用 17 位触发器；red 为 43 个组合单元、10 级，blue 为 11 个、3 级。具体特化中仅 red 的门级 RTLIL 成本不同，为 25 个单元、9 级。

# 两个写者和字节读取：HX8K 的端口选择

[并行](parallel.toml)和[仲裁](arbitrate.toml)只改变一项策略。两路 16 位输入分别按两位掩码修补同一张 256 行记录表，两路独立的 8 位读者按 9 位字节地址取样。写地址和读地址独立。

## 预先确定的判据

1. 对两版送同一批请求。每拍用一张 512 字节表先读再写，停读保持上次字节。上电先写满，不从器件初值推断语言的未初始化位。复位清读结果、保留表并禁止新写。独立核对沿前和沿后输出及授权。
2. 同址字节掩码相交才算冲突。并行版拒绝整对相交写，调用方先重发 A 再重发 B；轮转版只重发未获准的一笔。重发沿不重复读。独立统计授权、同时写入、冲突、重试拍、读停顿和总拍数。
3. 在相同 HX8K-CT256 引脚、25 MHz、种子 41 下比较两版。字级 RTLIL 映射后、布局布线后与位流反解后逐拍回放，不以工具退出码、单元统计或最后读值代替。
4. 核对每个实际 RAM 的模式、位置、读使能、字地址以及落地的写使能、地址、数据和低有效掩码。每次合法授权在下一沿写入两份副本，复位沿也要保留上拍已接受的写。任一重复写、漏写、错位或读取旧值不符都算失败。

## 先用十一拍定位接线问题

以下命令从仓库根运行，`xumi` 为本次构建。需要 Yosys 0.52、相邻的 yosys-abc 和 Icarus 12.0，`XUMI_ICE_ROOT` 指向含 `share/yosys/ice40/cells_sim.v` 的安装前缀。

```sh
d=experiments/stage138/device
out=$(mktemp -d)
xumi=target/release/xumi
"$xumi" memory generate "$d/parallel.toml" --out "$out/parallel"
src="$out/parallel/capture.xum"
"$xumi" "$src" --events "$d/capture.jsonl"
"$xumi" mapping "$src" --require ram --target "$d/hx8k.toml" \
  --yosys "$(command -v yosys)" --abc "$(command -v yosys-abc)" \
  --replay "$d/capture.json" --vectors "$d/capture.jsonl" \
  --model-root "$XUMI_ICE_ROOT/share/yosys/ice40" \
  --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)" --out "$out/map"
```

[事件](capture.jsonl)第 2 拍写入第 0 和第 255 行。第 3 拍两个口分别读这两行的低字节，结果为 `0xCD34`；同时两个写者按互补掩码将第 0 行改成 `0x56BA`。第 4 拍交换读取的字节顺序，结果为 `0xBA56`，两个写者争用低字节，授权为零。第 5、6 拍分别重发。随后两拍交替停读和更新，复位后读回末次写入的 `0x44`。最后一拍返回 `0x56CD`。

[映射配置](hx8k.toml)要求每个声明按 `bank_suffix = ".0.0"` 找到自己的硬 RAM。[回放合同](capture.json)绑定该综合版本的单元数和原始模型，另外核对每个块的读写时钟、行号最低位和最高位直连。行号不含字节地址的最低位。首个时钟低电平只作启动，检查余下 21 个事件。

## 相同请求下的器件代价

[实测](results.json)基于生成器 `f4ba04e9`、多银行映射 `1c5b4898`。两版都完成 [1,156 批请求](oracle.py)中的 1,154 笔有效写（1,540 字节）与 1,794 次有效读，含 56 次同址掩码相交。按 25 MHz 计算，**并行版省 417 拍，即 16.68 µs，多用 2,387 个 LC 和 2 块 RAM**。只有在系统需要同沿双写或确实受重试限制时才值得支付这部分成本。

| 策略 | 总拍数 / 重试拍 | 同拍双写 / 其中同址 | LUT4 / FF | LC / 块 RAM | 同域建立估计 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 仲裁 | 1,685 / 529 | 0 / 0 | 109 / 67 | 148 / 2 | 211.149 MHz |
| 并行 | 1,268 / 112 | 473 / 272 | 2,413 / 644 | 2,535 / 4 | 109.553 MHz |

使用相同的 95 脚分配、`synth_ice40 -nocarry`、heap、router1 和种子 41。并行版对每字节维护最近写者，地址选择和更新需要额外逻辑。两版均以字为单位存入 256×16 硬 RAM；读结果用沿上采样的字节地址最低位选半字，独立停读时须一并保持。LUT 和 FF 在映射网表上统计，LC 是实际打包单元数。单种子估计不含保持、I/O 和板级验证。

- 每个版本分别检查解释器、原始 iCE40 模型下的映射网表、布线网表和位流反解。仲裁版每路 3,369 个观察点，并行版每路 2,535 个观察点。Icarus 对布线网表的 `q`、`grant` 报双向端口，测试台只读取这两项。未加 SDF。
- 位流回读按实际块位置核对时钟、读地址和使能，将写地址、反序写数据和低有效掩码还原为逻辑位序后交给 `xumi replay writes`。每版共 2,308 次物理写、24,640 个有效位。仲裁版 4 次、并行版 8 次在复位沿落地，均为上一拍已接受的写。重复登记第 6 事件的落地，两版都在第 6 事件报 `duplicate`，指向第 4 事件的接受。
- 仅将目标配置后缀改为 `.0.1`，实际 RAM 数不变，但无法对应声明，拒绝发布。恢复后用 `--check` 从输入重建并核对原交付。

## 将读有效位的复位和使能显式分开后

对照冻结稿 `f76c38c4`，两策略的输入、映射输出、布线输出及位流反解后的逐拍引脚日志完全相同。每版各有两个 `SB_DFF` 换为 `SB_DFFESR`；并行版从 2,415 降到 2,413 个 LUT4，仲裁版的 LUT4 数不变。精确回放合同随实测的单元清单更新，仍核对同样的 16 处直连和 21 个事件。

同一布局种子下并行版维持 2,535 LC，同域建立估计从 112.752 降到 109.553 MHz；仲裁版从 146 增为 148 LC，同域建立估计从 189.825 升到 211.149 MHz。两版均满足本次 25 MHz 的内部建立要求。RAM 位置也随之变化，这组数据不足以推断改写能普遍减小面积或缩短路径。

## 从仓库根复测

[隔离验收](check.sh)需要 Linux、Bash、bubblewrap、jq 和前述工具。仅挂入临时工程、编译器、选定的 EDA 工具、模型及运行文件，不挂载仓库或 Python。[完整器件复测](__main__.py)另需宿主 Python 3.11+、nextpnr-ice40 0.9-3、IceStorm（含 `icebox_vlog`），工具环境见[第 119 阶段](../../stage119/device/README.md)。运行目录下的 `chip.trace`、`bank_*.json` 分别保留引脚读数和逐块写沿。

```sh
bash "$d/check.sh" "$xumi" "$(command -v yosys)" "$(command -v yosys-abc)" \
  "$(command -v iverilog)" "$(command -v vvp)" "$XUMI_ICE_ROOT/share/yosys"
python3 -m experiments.stage138.device --compiler "$xumi" --out "$out/run"
diff -u "$d/results.json" "$out/run/results.json"
```

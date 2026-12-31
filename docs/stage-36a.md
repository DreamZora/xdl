# 36a · iCE40 HX1K 有初值的同步 RAM

[普通 Xumi](../experiments/stage36a/Ram.xum) 的 `read_old` 在 HX1K 上保住了一个 256 × 16 RAM 块。从 4,096 位配置初值到复位后重新读出的数据，解释器、SV、映射原语、布线单元和位流解码引脚均符合[独立数组判据](../experiments/stage36a/oracle.py)。基线编译器的 `read_new` 行为正确，但映射成触发器后放不下。用[显式旁路](../experiments/stage36a/bypass/Ram.xum)返回新值能恢复块 RAM，额外占用 75 个逻辑单元。

## 同器件对照

按[事前约定](../experiments/stage36a/README.md)，固定 TQ144、[68 个封装脚](../experiments/stage36a/pins.pcf)、主钟 25 MHz、种子 41、heap 和 router1。Xumi 基线为 `97c38cb`，SV 用 Yosys 0.52 的 `synth_ice40 -device hx`。表中前三项是映射资源，后两项是 nextpnr-ice40 0.9-3 的布局布线结果。频率是同域估计。

| 写法和镜像 | SB_RAM40_4K | FF | LUT4 | LC | MHz |
| --- | ---: | ---: | ---: | ---: | ---: |
| [读旧值](../experiments/stage36a/old.bin.gz) | 1 | 73 | 75 | 118 | 240.91 |
| [镜像单比特故障](../experiments/stage36a/flip.bin.gz) | 1 | 73 | 75 | 118 | 240.91 |
| 原生读新值，基线 | 0 | 4,112 | 8,032 | 需 12,130，容量 1,280 | 未布线 |
| [读旧值加旁路](../experiments/stage36a/bypass.bin.gz) | 1 | 105 | 134 | 193 | 226.40 |

只把原例 `read_old` 换成 `read_new`，Yosys 就无法合并读口输出寄存器，记录 `using FF mapping for memory Ram.cells`。4,096 个 SB_DFFE 和 16 个 SB_DFFESR 通过映射后回放，随后 nextpnr 在放置时报告 LC 不足，没有生成配置。这条反例专门针对基线，后续后端应单独对照。

旁路用两组 16 位寄存器同步保存同址命中掩码和写入数据，沿后只替换命中位，读关闭时与旧读口同时保持。没有增加可见延迟。另用[解释器对照](../experiments/stage36a/bypass/README.md)逐一遍历 65,536 个写掩码，外加三种参数配置，两种实现各验 148,004 拍。取消旁路掩码保持会在第 259 拍出错。

## 初值与复位

[工程](../experiments/stage36a/xumi.toml)用 `[images]` 绑定 DATA。先核对[锁](../experiments/stage36a/xumi.lock)、网表中的镜像摘要和 SV，再按 `(0x9e37 × 地址 + 0x5a91) mod 65536` 独立计算每个字。每条完整轨迹 5,450 拍，共 10,899 个 16 位样本。第一拍同步复位前读口尚无合同值，只从第一个上升沿后开始比。此后沿前 P、沿后 S 均查全字，X 或 Z 会失败。

| 拍次，从 1 计 | 激励和必须观察到的行为 |
| --- | --- |
| 1～257 | 高有效复位压制地址 173 的写入。顺序读全数组，第 175 拍沿后得到 `45bc` |
| 258～262 | 同址写 21，读旧值给出 `5514`，读新值给出 `cafe`，下一拍均为 `cafe`。关读时写 97 的高字节，输出保持，恢复读取为 `ca68`，随后全零掩码不改变该字 |
| 263～585 | 64 次异址并发。第 327 拍写入 255，接着两拍复位分别试写 255、97，读开和读关时输出均清零。第 330 拍读出 `194b`，逆序查全部已写和未写地址 |
| 586～5,450 | 关读时重新写满 256 个字，每次只反转一位，遍历全部 4,096 个位置，每行再读。复位后按置换顺序读遍所有地址，均为初值的逐位反码 |

故障仅翻转地址 173 的第 11 位，地址和位从零计。原锁以 `E_LOCK` 指向 `images.DATA.sha256`。只在测试副本重锁，解释器和四条硬件轨迹的首差都在 175 S，读得 `4dbc`。与正确预期共差四个样本，分别是首次和保留扫描的沿后及下一拍沿前。故障轨迹也逐点与改错一位的独立数组比较。

## 配置和模型边界

三份位流各 32,220 字节，解包后再打包逐字节一致。[核查程序](../experiments/stage36a/audit.py)按 16 位模式的物理位序 `0,8,4,12,2,10,6,14,1,9,5,13,3,11,7,15` 核对映射、布线、解包文本与解码逻辑的全部 `INIT_0` 至 `INIT_F`。RAM 位于 `X3/Y3/ram`，读写模式均为 0，两个上升沿时钟同接 21 脚。正常与故障的解包文本及解码逻辑只相差 `INIT_A[221]`。

[测试台](../experiments/stage36a/bench.sv)固定脚号，直接回放 `icebox_vlog -D` 输出。解码后仍需 Yosys 的 `ice40/cells_sim.v` 执行 SB_RAM40_4K，核对模型摘要和 Icarus 实际展开的原语，不补初值或改模型。布线单元仿真仅有一条 `q is coerced to inout` 告警，来自 SB_IO 的双向封装端口。解码后检查 16 脚均为输出，测试台只采样。

结果只覆盖该配置的数字行为和已知输入。无镜像 RAM 的初态仍为未知。未模拟上电配置过程、电气或物理传播延迟，未签核保持与 I/O 时序。归档配置仅供数字仿真，不用于板卡下载。

## 从仓库根复测

Python 3.11+ 可跑七项离线检查。位流重放需 IceStorm 20250207、Icarus 12.0 和原始模型。按[阶段 11](stage-11.md#行为验证和重跑)准备工具路径，每次指定空输出目录。重放不需要编译器或布局工具。

```sh
python3 -m unittest discover -s experiments/stage36a -t .
python3 -m experiments.stage36a --replay "${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v" --out target/replay36a
```

[完整驱动](../experiments/stage36a/__main__.py)还需要 Yosys、ABC、nextpnr 和对应 chipdb。固定旧编译器以保留原生读新失败对照。以下使用历史文件名与工程锁，请在[更名前的检出](https://github.com/DreamZora/xumi/tree/v0.1.0a1)中执行。

```sh
mkdir -p target/source36a
git archive 97c38cb Cargo.toml Cargo.lock build.rs src examples stdlib | tar -x -C target/source36a
cargo build --locked --release --manifest-path target/source36a/Cargo.toml --target-dir target/compiler36a
xdl=target/compiler36a/release/xdl
python3 -m xdl_tools project experiments/stage36a/xdl.toml --compiler "$xdl" --locked
python3 experiments/stage36a/bypass/check.py --compiler "$xdl"
python3 -m experiments.stage36a --compiler "$xdl" --out target/ram36a
python3 - <<'PY'
import json
from pathlib import Path
reports = []
for directory in ("experiments/stage36a", "target/ram36a"):
    result = json.loads((Path(directory) / "results.json").read_bytes())
    print(directory, result["tools"]["sha256"].pop("compiler"))
    reports.append(result)
if reports[0] != reports[1]:
    raise SystemExit("RAM reports differ")
PY
```

同一编译器两次独立重建的[报告](../experiments/stage36a/results.json)及三份压缩配置逐字节相同。从 `97c38cb` 另建编译器再跑，报告只差编译器摘要（归档为 `5315edc0` 开头，独立构建为 `0c84a40e` 开头），配置仍逐字节一致。各组原始证据保留在输出目录，`synth.log`、`route.log` 记录推断与放置，`chip.log` 记录解码后的逐拍引脚值。

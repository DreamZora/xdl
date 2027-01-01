# 第 175 阶段 · Xumi 原生生成位流与独立回读

## 从工程直接生成镜像

`xumi implement` 在同一进程内完成电路展开、逻辑映射、放置、布线和位流编码。除设计与约束外只需[显式器件数据](../experiments/fabric/contract.md)，不运行包脚本或外部 EDA。以下以[三位计数器](../experiments/stage175/native/counter.xum)为例。先解出 [iCE40 纯数据包](../experiments/fabric/ice/README.md)，将 `DATA_ROOT` 指向包含器件目录的根路径：

```sh
work=$(mktemp -d)
cat > "$work/pins.json" <<'JSON'
{"part":"hx1k","package":"tq144","pins":{
  "clk":"21","rst":"112","enable":"113","q[0]":"74","q[1]":"75","q[2]":"76"}}
JSON
printf 'timing for counter { clock clk = 25MHz }\n' > "$work/board.xumt"
xumi implement experiments/stage175/native/counter.xum --timing "$work/board.xumt" \
    --device-data "$DATA_ROOT/hx1k-tq144" --pins "$work/pins.json" \
    --seed 1 --out "$work/result"
```

- `image.bit` 是器件镜像。必须给出尚不存在的输出目录；错误封装、缺线或资源冲突不能发布半份交付。
- `circuit.json` 和 `layout.json` 保留分解后的单元、站点和每条线的开关。用 `report.json` 核对输入、器件、两个数据文件、网表、布局及镜像的身份。硬件资源分列，触发器占用的逻辑位置不能再作为独立 LUT 使用。
- [布线时序](../experiments/fabric/timing.md)看 `timing_analysis` 的路径、负裕量和缺弧。生成镜像不等于通过时序。工程改用清单时从 `xumi implement examples/mapping/xumi.toml --config split` 启动，将 HX8K-CT256 的[50 根引脚](../extensions/ice40/boardless/hx8k/pins.pcf)按上例填入 JSON，保留清单约束。

### 回读必须从镜像开始

[独立验收](../experiments/stage175/native/README.md)在无 Python、无仓库、无外部 EDA 的隔离环境运行生产命令，再把镜像交给另一个目录中的 IceStorm 和 Icarus。只有在从真实字节恢复了引脚、逻辑、触发器、RAM 和所用 DSP 并通过原始台架后，才能记录为独立数字回放。生产方网表和布线图只用于另一项交付一致性核对。

**RAM 的读写边沿。** [Yosys 0.52 对同址冲突的说明](https://yosyshq.readthedocs.io/projects/yosys/en/v0.52/getting_started/example_synth.html#memory-blocks)指出 `SB_RAM40_4K` 在同周期同址读写时没有旧值保证。原生 `ram_fall_256x16` 在上升沿先读并锁存写事务，下降沿才写存储。复位抑制当前逻辑沿的写入，不能取消前一上升沿已经接受的写。首次时钟从低开始并在上升沿复位；停在高电平时待写状态一直保留到下降沿。写侧新增状态和半周期建立预算必须计入成本，不用正沿建立数据替代缺失的负沿弧。

**UP5K 读回差异。** [IceStorm 参考解码器](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icebox/icebox_vlog.py#L728-L741)只对 8k 把上半块反相位用于写钟。公开芯片表的 `ram/WCLK` 在 HX1K 下半块、UP5K 上半块，与 [nextpnr 0.9 的位定义](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/bitstream.cc#L634-L646)一致。[独立读回器](../experiments/stage175/native/ram.py)先查每一块的真实时钟线及 `NegClk`，再核对解包位和连接；只在确认上述反置时修正模型与两个时钟端口。保留 `raw.v` 和校正后的 `chip.v`，不改镜像、数据或连线。两家器件无板卡，烧写、上电和电气行为为 `not_run`。

### 原生首轮未通过的原因

[Actions 53144156271](https://github.com/DreamZora/xumi/actions/runs/53144156271) 测试修订 `6bb38f0ab357b16343cbfc6bd1e2ac40543ffa20425e9b567e4e36943ae0fc1f`。[三款器件的计数器及工程回放](../experiments/stage175/evidence/53144156271/summary.json)各运行了三个种子，但计数器故障检查在封装核对时中止：程序拒绝了错误封装并给出 `E_DEVICE_DATA: pins require hx1k-wrong, data describes hx1k-tq144`，验收要求诊断明确包含目标或封装。另两款存在相同问题，后续计数器变异没有执行。修订 `1e005f75` 补全诊断名称。该轮 RAM 使用同沿数字模型，不能证明同址读旧；新判据和原反例均见[补充登记](../experiments/stage175/native/plan.md#两个边沿与交付绑定的补充判据)。

### 原生第二轮：18 份镜像全部完成独立回放

[Actions 53145897249](https://github.com/DreamZora/xumi/actions/runs/53145897249/job/164573892305) 核验修订 `9f094062d944c1987ce241889ef31299331e0fb5750f850f7181fc7b34fb94e4`，数据修订 `icestorm-20250207-xumi-2`。三个器件各有一份计数器和一份工程，种子 1、7、41。每份计数器用 4 个 LUT、3 个触发器，回放 95 个观测点。下表是[三份工程的独立结果](../experiments/stage175/evidence/53145897249/summary.json)，次数按单个种子计，路径按种子顺序列出。

| 原生工程 | LUT / 触发器 / RAM / DSP | 镜像（字节） | 引脚观测 | 已知延迟的最长同域路径（ns） |
| --- | --- | ---: | ---: | --- |
| [HX1K 掩码 RAM](../experiments/stage175/evidence/53145897249/hx1k-41.json) | 109 / 90 / 1 / 0 | 32,216 | 3,079 | 7.644、8.298、7.974 |
| [HX8K 双路计数](../experiments/stage175/evidence/53145897249/hx8k-41.json) | 52 / 16 / 0 / 0 | 135,096 | 1,043 | 6.340、6.937、6.509 |
| [UP5K 双钟查表乘法](../experiments/stage175/evidence/53145897249/up5k-41.json) | 53 / 54 / 1 / 1 | 104,086 | 2,399 | 26.901、27.282、27.872 |

- **读写分离的代价。** 相比首轮，HX1K 从 49 增至 90 个触发器，UP5K 从 29 增至 54 个。分别有 41、25 个动态写侧输入经独立寄存器采样。每个种子核对了 1,540、800 对正负沿后的全部 256 个存储字。正沿后反转外部写输入、反转复位并各停钟一次，已接受的 736、121 次非空写仍在下一下降沿落地。UP5K 三个种子均检出原始读回模型为 `SB_RAM40_4KNR`、镜像配置为写钟反相的 `SB_RAM40_4KNW`，按上述协议纠正后回放。
- **反例及首差。** 交换计数器低两位、步长改 3，在第一个非复位沿分别得到 `010`、`011` 而非 `001`。HX1K 初值地址 173 的第 11 位改变后，首沿前即见 `45bc→4dbc`；低位掩码反转在第 258 沿得到 `fffe` 而非 `ffff`。HX8K 换用 `shared` 时右路首个非复位输出 `2b` 而非 `2d`。去掉写钟反相、换 DSP 模式、改器件包、内部单元名、站点或镜像均被拒绝，恢复后通过。
- **时序仍需单列。** [独立复算](../experiments/stage175/evidence/53145897249/timing.json)核对 HX1K 25 MHz、HX8K 100 MHz、UP5K 双钟各 20 MHz。已知完整路径没有负裕量。两组 RAM 均缺 41 条负沿建立弧，HX1K 的 41 条动态写入路径、UP5K 的 25 条不能估计裕量；UP5K 另 16 根掩码线为常量。时钟引脚缺弧、跨域路径和无约束外部引脚也不能计作通过。这些结果不能推断整机最高频率。

## 可选外部交叉验证

想知道一个工程能用哪种外部工具核对，可以先让 Xumi 读包和工程。下面的命令不启动 EDA，也不产生文件：

```sh
xumi physical plan ice40.hx8k:route --extension extensions/ice40/boardless/hx8k \
    --project examples/mapping/xumi.toml --config split \
    --part hx8k --package ct256 --require decoded_replay
```

在没有指定工具和模型时，`status` 是 `blocked`。先看 `selected` 的器件、封装、原语、工具链、时钟和回读范围，再看 `provides` 与 `missing`。缺少 `tool:yosys` 可以补工具；若要求的能力在包里不存在，例如 UP5K 的 `artifact:decoded_replay`，补工具也不能解决。改用支持该能力的包，或者保留缺项。不应把“有位流”改报成“已回放”。

这一接口解决 [F88](language-feedback.md#f88-物理流程仍依赖固定工具协议) 的外部对照问题。**在独立目录运行受信的外部工具，对照电路和硬件结果。** 结果标记为 `external_only`，不作为原生综合、布局布线或位流生成的证明。旧 [`physical check` 和 `diff --target`](stage-135.md) 沿用 [ASC 适配器](../src/commands/physical/asc/mod.rs)，不要求改用新任务。

### 同一工程和同一组输入

- `--project MANIFEST [--config NAME]` 复用工程解析、依赖锁检查与顶层核对。计划记录工程身份；执行结束前再次比对工程。这里不代跑工程测试。物理包不会自动成为设计的依赖。
- 任务中读取 `${input.source}` 的 Xumi 步骤须同时声明 `libraries = true`、`parameters = true`，接收工程的库映射、初值、约束和参数。不能再手工覆盖这些输入。独立文件则用 `--input source=FILE`，其余绑定按任务声明传入。
- `--part`、`--package`、可重复的 `--require` 限定接受的目标和产物。它们检查包的声明，不替代实测。工程已指定时钟时，有时序目标的包还要比对时钟数及频率。本版同一任务的目标频率为一个正整数 MHz，不用它表达异频时钟例外。

### 从计划到复核

按[可执行示例](../experiments/stage175/README.md)给出 `--input`、`--param` 和 `--tool`。只读的 `plan` 接受可选的 `--locked`，未验锁会显示 `lock_status: unchecked`。计划 `ready` 后审阅每个步骤的程序、实参、环境、输出和台架预期。程序由调用方指定，不能用脚本替代原生工具或替换当前的 Xumi。

1. 用 `xumi extensions --extension DIR --write-lock LOCK` 固定已审阅的包。用相同输入和 `--locked LOCK` 重新查看计划。
2. 把 `plan` 改为 `crosscheck`，显式添加 `--trust --out NEW_DIR`。命令不提供沙箱。只对受信的工具、数据、模型、任务授权；不能用普通 `extensions --run` 绕过物理检查。
3. 检查 `task.json` 的程序、数据和产物身份；查看 `physical.json` 的 `observed`，按项判断。若指定时序覆盖合同，另读 `coverage.json`。运行失败时没有新的成功交付。
4. 在相同调用后加 `--check`。Xumi 按**当前锁定的包**在新目录重建，比较稳定产物和原始回执，不根据旧回执执行命令。接受时标准输出包含 `verified: true`。旧目录不被改写。合法设计变化要另选新目录保存。

### 写一个外部对照包

从[完整任务](../extensions/ice40/boardless/hx8k/package.toml)和[对应清单](../extensions/ice40/boardless/hx8k/physical.toml)开始。沿用 [schema 2](stage-133-packages.md)：在 `[files]` 中注册清单，在 `[tasks.route]` 中用 `physical` 指向文件键。文件与步骤一起验锁。同一步可以产出多个文件，步骤的边界由工具决定。

`xumi-physical-task-v1` 清单包含 `device`、`primitive`、`toolchain`、`part` 和 `package`。在 `[artifacts]` 为每个角色绑定不同的稳定输出；`synthesis`、`route`、`image` 必填。用 `[[checks]]` 的 JSON 指针检查真实产物里的料号、封装或具体值，用 `[[matches]]` 在单元表中统计实际硬块。新任务应按自己的报告声明核对项，不能只根据任务名断言器件匹配。

| 证据 | 通过时能说明什么 |
| --- | --- |
| `synthesis`、`route`、`routing`、`image`、`decode` | `produced`：得到对应文件及摘要。单独产出不能证明行为正确。 |
| `roundtrip` | `identical`：解包后再次打包的内容与原位流相同。 |
| `restoration` | 从解包数据恢复配置。报告须区分 `configuration`（保留原布线）和 `independent`（独立恢复布线）。 |
| `mapped_replay`、`routed_replay`、`decoded_replay` | `checked`：对应步骤的标准输出满足声明的台架预期。数字行为的覆盖范围由台架决定。解码回放还须有配置恢复报告。 |
| `timing` | `setup_estimate`：检查 `fmax` 的时钟数、目标与达到的频率。覆盖需另验，[UP5K 样例](../extensions/ice40/boardless/up5k/coverage.toml)按模型、端点与弧核对。 |

未交付的角色是 `not_run`。保持与外部 I/O 不由这些频率判定，`signoff` 始终为 `false`。无板卡条件下，烧写、启动和电气行为均为 `not_run`。

### 无板卡验收

按[冻结判据](../experiments/stage175/plan.md)运行 [GitHub Actions 复验入口](../experiments/stage175/README.md#从新目录复验全部条件)。HX1K 验初始化和掩码写，HX8K 验层次工程与配置，UP5K 验双钟 RAM 与组合乘法。三者均测布局种子 1、7、41。两组 HX 用 `physical restore` 在原布线图上恢复 ASC 配置并回放，UP5K 仅核对位流往返。完整结果以同一修订的 `summary.json` 与各任务目录为准。第二家器件独立核对，不能用本组覆盖替代。

### 外部对照实测 · 2027-01-01

[GitHub Actions 53141781561](https://github.com/DreamZora/xumi/actions/runs/53141781561/job/164560994638) 测试修订 `0b0f236382943ecae510237835075ddde50eb871001bd55c313e8cdda4de296d`，Ubuntu 26.04 x86-64、[Yosys 0.52、Icarus 12 与 IceStorm](../experiments/stage175/evidence/53141781561/packages.tsv)、nextpnr 0.9 加 UP5K 组合乘法时序补丁。下表数值按种子 1、7、41 排列，行为次数是**单个种子、每个视图**的观测数。原始 [summary.json](../experiments/stage175/evidence/53141781561/summary.json) 中的 `native` 是 Xumi 解释仿真，物理实现均为 `external_only`。

| 目标 | LC / RAM / DSP | 引脚 | 映射、布线各自回放 | 同域建立估计 fmax（MHz） | 位流读回 |
| --- | --- | ---: | ---: | --- | --- |
| [HX1K-TQ144](../experiments/stage175/evidence/53141781561/hx1k/41/physical.json) | 211 / 1 / 0 | 84 | 3,079 | 184.47、193.72、201.21 | 配置恢复后再回放 3,079 次 |
| [HX8K-CT256](../experiments/stage175/evidence/53141781561/hx8k/41/physical.json) | 36 / 0 / 0 | 50 | 1,043 | 365.36、365.36、365.36 | 配置恢复后再回放 1,043 次 |
| [UP5K-SG48](../experiments/stage175/evidence/53141781561/up5k/41/physical.json) | 93 / 1 / 1 | 31 | 2,399 | 主钟 48.28、51.58、49.56；探测钟均为 228.05 | 位流往返相同，解码后行为未测 |

HX1K 每次核对了 4,096 位初值、736 次非空写和 5,952 个写入位。UP5K 每次观测到 121 次写入；[时序覆盖](../experiments/stage175/evidence/53141781561/up5k/41/coverage.json)包括 RAM 的 16 条输出弧、50 个输入端点、100 项检查和组合乘法的 204 条弧。删掉 `A_0→O_0`、混入其他种子的报告、改 RAM 初值或活动块数据、指定错误封装、换工程配置及篡改回执或位流均被检出。三组都在恢复后重建并复核了种子 41。保持、外部 I/O 与板级证据不在此结果内。

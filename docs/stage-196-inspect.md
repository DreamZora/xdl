# 第 196 阶段 · 从配置位查到站点，从报告查到选择原因

`xumi device inspect` 用[器件目录](stage-184-device.md)查配置位的可能来源，加 `--image FILE` 读回实际位值。只想知道选了哪种方案、次选为何落败，可直接查[实现报告](stage-185-hardware.md)。命令只向标准输出写一份 JSON。

## 器件作者：哪个端口对应这位配置？

从仓库根使用[公开单字节夹具](../experiments/stage184/description/README.md)。一次可指定多个查询；器件只装入一次，`matches` 按参数顺序返回。省略查询条件时先看 `modes` 中的角色和起始行、`pools` 容量及 `requires`。

```sh
d=experiments/stage184/description
xumi device inspect "$d" --site cell --bit 1 --switch a --bit 4
```

1. `cell` 的 `ports.I0` 把逻辑脚 I0、物理脚 low 和导线 south 连在一起。`line` 是站点位置，`mode_line` 是模式位置，行号从 1 开始。看 `function` 确认端口顺序、局部函数和时序弧，再查 `resources`、`claims` 与 `share` 区分互斥资源、用量和共享关系。
2. 位 1 的 `owners` 指向站点 cell、逻辑参数 1。`value_if_one=true` 表示参数为 1 时写 1，为 0 时写 0；反相字段则相反。仅把示例的 `address` 改成 `["low","high"]`，同一位应对应参数 2。模式名不变，物理行序已经变了。
3. 开关 a 的 `from/to` 是 east → south，`delay_ps=7`，不反相。两条边即使端点相同，也要按开关名分别查 `writes` 和各角的 `corners`，不能跨图复用 `index`。角表中的空延迟不表示零延迟。
4. 开关 a 导通要求位 4 为 1。站点固定写入、参数和开关都可能指向同一位；组写入还会列出 `group`、`triggers` 与 `member`。`default` 是初值，`owners` 列出潜在用途，不说明哪几项在某次实现中同时生效。

源目录和编制包的行号都对应原始 `device.toml`。紧凑的 `device.json` 加 `switches.bin` 只有站点名、线号和开关序号；按位查开关用 `from_id/index` 回到该图，不能用 `--switch` 猜名字。未知对象和越界位号会使整条命令失败。查询仍要检查完整数据；例如，哪怕只查一个开关，缺一行必要的表偏移也会报错。

## 只有镜像和器件目录，如何读出真值？

把 `--image` 放在目录后、各查询项前。用下面的[单字节样例](stage-184-device.md#从一个字节核对接线)模拟收到的两个文件，不需要原工程、布局或报告：

```sh
d=experiments/stage184/description
work=$(mktemp -d)
printf '\156' > "$work/xor.bit"      # 0x6e
printf '\116' > "$work/and-not.bit"  # 0x4e
for file in "$work"/*.bit; do
    xumi device inspect "$d" --image "$file" --site cell --bit 2 --switch a
done
```

| 文件 | `cell.values`（逻辑行 0～3） | 配置位 2 的 `value` | 开关 a 的 `compatible` |
| --- | --- | --- | --- |
| `xor.bit` | `[false,true,true,false]` | `true` | `true` |
| `and-not.bit` | `[false,true,false,false]` | `false` | `true` |

按 `matches` 的请求顺序查看结果。位 2 对应输入 `a=0,b=1`：异或改成 `a & !b`，只有这一行从 1 变为 0。即使只查一位，也会检查**完整镜像**。省略查询项可只查器件摘要和 `image`：文件字节数 `bytes`、传输包数 `packets`、跳过的包数 `skipped` 及裁去的尾零字节数 `trimmed_bytes`。

- **位**：`value` 是读回值，`sent` 表示该位是否由镜像显式传输。省去的零和实际发送的零都有 `value=false`，只有前者 `sent=false`。`default` 仍是器件初值。例如 `xor.bit` 的位 0 初值为 1，镜像写入了 0。
- **站点**：`values` 按参数编号解读，已经处理物理行序和反相。同一参数有多份物理写入且指向不同逻辑值时，该项为 `null`。未用模式也可能读出完整参数。
- **站点或开关**：`compatible` 仅说明固定写入要求是否全部满足。没有固定写入时也为真，不能据此认定已选中。器件格式若不含型号标识，读回成功也不能独立确认型号。

连续使用同一 `when` 的包成组判断，包边界须由固定格式或长度字段确定。格式有歧义、超出搜索预算或[帧检查失败](../experiments/stage196/inspect/image.md)会报 `E_DEVICE_INSPECT`，不输出部分结果。先核对原包修订、长度和文件内容。读回依据所给的编码规则，不能代替独立的电路行为回放。

### 多个坐标共用同一条指令

若读取长序列时报 `conditional packet search budget exceeded`，先区分**回退成本**和**实际歧义**。[旧版反例](../experiments/stage191/conditional.md)的 4,096 个条件帧各有不同前缀，只有一种合法解释；旧版本得到结果后还要逐个试跳过每一帧。

读回器现在只在首包已经匹配、准备退回同一字节位置时跳过确定不可能的组。按首包前缀和固定数据的位置及内容筛选；有裁零时只用前缀。碰到必选包、字段位置不同或标签重复，仍按原顺序验证。真正存在多个合法读法时仍会拒绝；如果器件格式允许，可给首包添加唯一坐标。不能为了通过检查而从描述中删去有歧义的帧。

## 哪些开关能接到同一根导线？

只有接收端时，先用 `--wire` 查所有指向它的开关。比如接到 `cell.I0` 的线是 `south`：

```sh
d=experiments/stage184/description
work=$(mktemp -d)
printf '\156' > "$work/on.bit"
printf '\146' > "$work/off.bit"
xumi device inspect "$d" --image "$work/on.bit" --wire south --bit 4
xumi device inspect "$d" --image "$work/off.bit" --wire-id 2
```

第一个结果的 `matches[0].incoming` 里有开关 a，从 east 到 south。第一份的 `compatible_count` 是 1。第二份是 0：开关 a 的 `conflict` 指出位 4 应为 1，实际写入 0。若零来自省略，`actual` 仍为 false，`sent` 为 false。冲突取该开关配置要求中首个不同值。未指定镜像时只列连接，不返回相容性或冲突。

- `--wire NAME` 严格按名称查，`--wire-id N` 只认本图编号。紧凑包用后一种，名称和声明行是 `null`。重复查询按请求顺序返回，开关按 `from_id, index` 排列。
- 每条平行边单独计算，反相看 `invert`。无配置要求的边总是相容。这里数的是相容开关，不是不同的驱动数；只有一个相容开关也不证明这根线被使用。无入边的导线仍可能直接连到站点。核实已选通路需结合实际布局和独立回放。

## 工程作者：为什么没选占用最少的方案？

用[九条路](../experiments/stage185/hardware/README.md)生成一份原生报告，输出目录须不存在。之后可把 `report.json` 单独交给审阅者。命令只读指定文件，不按记录中的路径加载工程、查找同目录的其他产物或重新运行优化。

```sh
d=experiments/stage185/hardware/lanes
xumi implement "$d/lanes.xum" --device-data "$d" --pins "$d/pins.json" \
    --opt area-3 --out choices
xumi device inspect --report choices/report.json
```

先看顶层的 `config`、`seed`、`pins`、`resources` 和 `image_sha256`，确认是哪次交付。再看 `selection`：

- `source` 和 `profile` 给出请求来源与生效档位。未请求优化时整个 `selection` 为 `null`，不推断默认档或锁定状态。
- `counts` 区分候选数、硬拒绝数、被支配数和进入排序的数量。`mapping_failures` 列出未能形成可比较方案的错误；`search_conflicts` 是已产生方案的搜索中仍遇到的典型冲突，不能把冲突数当作淘汰的候选数。`layouts_exhaustive` 是原报告中的布局枚举标记。
- `winner` 和 `runner_up` 列出映射方案名、按逻辑单元排列的站点以及各网络采用的开关，`routes` 中每项为 `[网号,开关列表]`。网号只在本电路内有效，开关列表按身份整理，不代表逐跳路径。查看[九档排序规则](stage-185-policy.md)时按 `criteria` 顺序比较 `score`，数值越小越优。`decided_by` 说明最先拉开差距的比较项。
- 1000 ps 时，`area-3` 先比资源压力，首选 lane1，经 q1 输出，占 15 份；次选 lane8 占 17 份。`winner_minus_runner_up.occupied.tracks=-2` 表示少用 2 份。对应的 `slack_ps` 差值为正才表示多出裕量。分数与裕量保留原报告中的精确字符串。

如果在副本中将周期改成 900 ps，再交付到新目录，lane1 的最长路径仍为 990 ps。有 90 ps 违例，即便它占用最少也要淘汰。看 `rejections` 中按原始原因分组的次数和一份物理示例；同一候选可能有多条原因，不能将次数之和当成淘汰数。

如果所有方案都被淘汰，`implement` 不会发布报告。对末行为 `E_IMPLEMENT: no eligible candidate: …` 的原始标准错误，可用 `xumi device inspect --report failure.log`。此时 `status=no_eligible_candidate`，没有胜者。339 ps 时最小违例仍有 1 ps，`witness` 只帮助定位；若模型不完整，可能连这样的见证都没有。

`--report` 解释原记录，不复算分数或核验交付文件。重复键、截断和失效的选择引用会报 `E_DEVICE_REPORT`。判断电路是否可交付仍需看完整时序覆盖、布局和独立镜像回读。[公开判据](../experiments/stage196/inspect/README.md)与[回归](../tests/fabric_device_inspect.rs)分别核对查询、拒绝和恢复。

## 比较两次物理交付

```sh
d=experiments/stage185/hardware/lanes
for goal in area-3 timing-3; do
    xumi implement "$d/lanes.xum" --device-data "$d" --pins "$d/pins.json" \
        --opt "$goal" --seed 1 --out "target/$goal"
done
xumi device diff "$d" target/area-3 target/timing-3
```

以下是[九站独立预期](../experiments/stage195/compare/README.md)。`sites` 应显示释放 lane1、启用 lane4；`switches.removed` 含 a1、b1、q1，`added` 含 a4、b4、q4。两份镜像的非零字节都是 `6e`，位置不同，`image.changed_bytes` 为 2。若只是同位置的真值改变，看 `changed_parameter_bits`，按站点上的逻辑参数位计。它不是物理写入数，镜像字节还可能受填充、裁剪和校验影响。

有层次的工程可按具名状态路径缩小范围。例如在两份[闸机交付](stage-195-systems.md)上，执行 `xumi device diff "$DEVICE" old new --instance ledger`。按 `cells[].name` 对齐两个 `earned` 位，分别看 `before`、`after` 的单元类型和位置。只在一边存在时，另一侧为空。该范围不含同前缀的兄弟实例，也不把共享组合表归属于某一个调用者。资源、时序覆盖、镜像的变化仍是整机值。

- 全局查询按同一图的站点和选中开关集合比较，不把临时表号当成稳定名字。紧凑包的开关返回 `[起始导线, 出边序号]`，具名图返回开关名。开关差值不是逐网时序分析。
- 比较要求两边都保留 `report.json`、`circuit.json`、`layout.json`、`image.bit`。工具核对器件及交付物身份，按报告引脚和给定器件重建配置，复查共享资源和镜像。不会从报告中的路径启动程序或重跑布局。单独的 `inspect --report` 不需要这些伴随文件。
- `before` 和 `after` 中的覆盖与时序结论来自原报告，不会因比较成功而变为签核通过。结果说明物理差异，不能证明两个设计行为等价，也不能代替独立的位流解码。

## 裸镜像实测

[两套解包程序](../experiments/through197/kits/README.md#裸镜像检查结果--53226188380)用同一条命令核对了三种 iCE40 与三份 GateMate 文件。GateMate 的全零 RAM 需要实际传输 5,120 字节，而未使用的 RAM 不需要发送。两者光看 `value=false` 无法区分，须另查 `sent`。

[本机 TD 对照](stage-194-eg4.md#只给-xumi-镜像和数据描述能读回同一批表吗)另测 12 个完整历史文件。改错行序时文件传输仍然合法，和原始方程分开核对才发现有 19 张表不符。器件来源与修订仍须独立确认。

# 固定三脚图上的新组合（预登记）

起点 51141853。固定 Actions 53313691404 的 b8f04b7f、[三脚源码](../pins_only/divider.xum)、断网主机 connected-14 的 pack 与 base/all/restore 约束，不再训练或改图。其归档原稿覆盖 4,400 位，实写 4,392 位，主帧漏 5 个 1。可动的是 16 行表中的低四行（合法 KEY 0…3）、23 对 clear/load 复位和两套已测钟轨。旧[单表](../README.md)测过 KEY=2，但[七稿](../joint.md)只改过计数位 0、22，从未组合下表两个互补的非零复位字。两字使其余 21 位也各翻一次。

| 稿 | KEY | INIT | 钟 | 相对原稿主帧差位 | 释放后第几次有效计数翻灯 |
|---|---:|---:|---|---:|---:|
| base | 3 | 0 | base | 0 | 6,000,000 |
| near | 2 | 5,998,973 | all | 63 | 3 |
| inverse | 2 | 2,389,634 | base | 11 | 3,609,342 |
| restore | 3 | 0 | restore | 0 | 6,000,000 |

变位应恰为第 3 与第 2 行、14 或 9 个对应 REGSET，另在 all 加 47 个时钟变化。两新稿相差 70 位。按 23 位全部状态及两种灯值，旧值等于 5,998,975（原稿 5,999,999）才归零并翻灯，否则加一回绕。先独立原生交付，再由原用户接线按计数网名改复位、手写表方程并用 TD 重载。检查每个绝对位、全部 1,259 主帧差分和遗漏集合，要求漏位与原稿完全相同且无多写。错改一处复位和一处表行应分别检出，撤回原生全字节恢复。只记实测，不用差异补包。

## 同机复跑

仅限获准主机，使用 [connected-14](../connected/README.md) 已编制图、join-plans-2/inputs 的用户接线、[表训练原件](../replay.py) 和 Actions 53313691404。A 为私有 through197 根，TD 与 LICENSE_DIR 分别指向 TD 2026.2_SP1_NL 和许可目录。NEW、SCAN 与 SUBSETS 均为尚不存在的私有路径。保留输出，不能用新结果覆盖旧失败。

```bash
NEW="$A/tdcarry/novel-new"
SCAN="$A/tdcarry/novel-scan"
SUBSETS="$A/tdcarry/novel-subsets"
(
  set -e
  flock -x 9
  novel=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.novel --archive "$A")
  "${novel[@]}" --out "$NEW" produce
  taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode --mode encode \
      --td-root "$TD" --license-dir "$LICENSE_DIR" --inputs "$NEW/inputs" --out "$NEW/loaded"
  "${novel[@]}" --out "$SCAN" probe
  "${novel[@]}" --out "$SUBSETS" subsets
  "${novel[@]}" --out "$NEW" audit
) 9>>"$A/.td-session.lock"
```

produce 先依次尝试四份原生交付，允许记录 inverse 的联合搜索耗尽以继续做独立对照。probe 固定 KEY=2、原钟，分别测试全零、inverse 各置位单独为 1 及原缩减序列。subsets 再查 29,184 的全部 16 种子集（含零和本身）。audit 只在交付成功时按原生传输回放；未交付的稿单列 TD 回放，不能计作原生通过。原版 audit 保存 audit.json 后以非零状态报告 inverse 未交付。

## 已知两题换图复验（不计新盲题）

5a452ad7 后预登记：保留原 connected-14 的全部判据与失败，再只把 pack、器件声明和同名约束换到 connected-16。其旧七稿已经补齐 1 个复位和 4 个使能位，预期本次 4,405 个绝对位置正确、所有主帧漏写和多写均为零，变位集合与上表相同。仍须四稿全部交付，极小反例和各真子集单列。原始 TD 重载沿用 novel-2，重新生成的用户计划必须逐字节一样。新程序先验 [e4243a6c](https://github.com/DreamZora/xumi/actions/runs/53318443495)，再按相同顺序复查定向可达性候选。

同机重放已冻结的两题时仍在上述锁内，沿用 novel 命令数组。使用新的 NEW、SCAN、SUBSETS，REFERENCE 指向包含 inputs 和 loaded 的原 novel-2。重放不再运行 TD，原生交付不挂载 REFERENCE。旧图把 connected-16 换为 connected-14。

```bash
replay=("${novel[@]}" --build 53318443495 --graph connected-16)
"${replay[@]}" --out "$NEW" produce
"${replay[@]}" --out "$SUBSETS" subsets
"${replay[@]}" --out "$NEW" --reference "$REFERENCE" audit
```

比较原缩减路径时另跑 `"${replay[@]}" --out "$SCAN" probe`。用冻结版 aa1da1ab3 的 `experiments.stage197.tdcarry.standalone` 盲读时，指定 `--device "$A/tdcarry/connected-16/data/device.toml" --image "$NEW/near/delivery/image.bit" --out "$FRESH"`，仍须同锁、同 CPU 和新私有目录。

[64575bfa](https://github.com/DreamZora/xumi/actions/runs/53319933140) 用 `--build 53319933140`，两图分别执行 produce、subsets、audit。读回 inverse 时把 near 换为 inverse。另对两图 SUBSETS 下每份 `probe数字/delivery/image.bit` 用对应图的 device.toml 分别运行同一隔离读回，比较 initial 与目录中的十进制数，要求 KEY=2、终值 5,998,975、与垫同轨 26、16,777,216 状态零误差。见[复核结果](../../../../docs/stage-194-eg4-novel.md)。

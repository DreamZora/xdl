# EG4 四个配置字的可检验边界

2027-01-02，基线 `736aa1a11`。先登记，再运行。[旧读取器](../../td/frames.py)验四条命令的形状和 CRC，不检查字值；[旧选项试验](../transport/properties.py)整体比较命令，未逐位检查错项定位。旧格式例有 C5，不能作 C4 的预期。只在既有同机隔离条件下做对照，不生产镜像。

1. 重用 [TD 重载入口](../transport/options.py)和 join-plans-2 的原灯。只改 time_info，按显式 on、off、恢复 on 重载，检查实际属性、诊断与 PNL。预期只影响文本，二进制区与旧版号试验 original 完全相同。若文件头长度变化，保留旧固定长度判定的失败，单列二进制区比较和两项文件校验结果。若实际命令变化，停止按不变处理。
2. 以原灯为对照，不预设四个字值。对每个独立十字节命令逐位修改 32 位载荷并重算局部校验。每次先证明命令结构与校验可通过，再要求指出唯一命令与大端字的确切位号；另拒绝 C5 冒充 C4、交换 C2/C3、每项局部校验错误，恢复后重新比较。只在内存处理单条命令，不拼装可下载文件。复核旧版号 0xA5 和未用脚下拉两份正控，必须有 C1 差异。
3. 不从相等性推出上电行为、默认值或其他工程的正确设置。没有逐位来源就保留四条缺口。原始输入、日志及运行报告只留在本机私有归档。

## 复跑

仅在获准的同机环境，A 为私有 through197 目录，TD 为 TD 2026.2_SP1 根，LICENSE_DIR 为授权目录，OUT 为 `$A/tdcarry/headers-*` 下未用过的运行路径（如 `$A/tdcarry/headers-2`）。需保留 `tdcarry/join-plans-2/inputs/base.{adc,pnl}`、`transport-cmd-version-1/{original,va5}` 和 `transport-cmd-pads-1/pulldown`，后两组亦位于 tdcarry。

```sh
flock -x "$A/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdcarry.headers \
  --archive "$A" --out "$OUT" --td-root "$TD" --license-dir "$LICENSE_DIR"
```

看 OUT 内 report.json 的 cases 和 rejected；[本次结果及适用范围](../../../../docs/stage-194-eg4-headers.md)。不运行原生生产程序。

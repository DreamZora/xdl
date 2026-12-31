# 同地址双口硬宏资格检查

## 独立判据

用[逻辑双口表](table.toml)和[原始请求](requests.jsonl)。首拍同步高复位，第一对完整写入把 0、255 两个地址填上不同数据。同沿读写要返回旧数据。同一字节重叠的两个写者都不能获准，按低端在先逐个重试。两个互补的字节写同一字时须合并；跨复位读回验证数据保留。只有首次复位以后的已预填数据可用于判定。请求中的 `addr`、`mask`、`data` 都是低端口在低位。

同一扩展任务应能用[第 138 阶段的原始模型](../../stage138macro/README.md)重新核对引脚、实际写入，再以同一份映射结果独立核对本题的逐沿输出。错口宽、深度、掩码粒度、宏未映射、黑盒、模型缺失、任务失锁或响应错误均不能交付。对照只判断这些逻辑访问及数字模型，不给出物理时序结论。

## 选定一个映射结果

从仓库根开始。本例需带选择入口的单个 `xumi`、Yosys 0.52 及同目录 ABC、其随附的 QuickLogic qlf_k6n10f 模型、Icarus 12 和 vvp。以下假定外部工具位于 `/usr/bin`、模型位于 `/usr/share/yosys`。其他安装位置请先修改副本中的[显式路径](model.toml)。所有相对路径和扩展锁均相对这份配置所在的目录。审阅[包任务](../../stage138macro/quicklogic/package.toml)、工具与外部文件后才可加 `--trust`，运行时不会自动搜索芯片包。

```sh
x="$PWD/target/release/xumi"
w=$(mktemp -d)
cp -R experiments/stage138macro/quicklogic "$w/package"
cp experiments/stage132/physical/dual_port.xum experiments/stage132/physical/macro/xc7_pair.v "$w"
d=experiments/stage149/macro
cp "$d/model.toml" "$d/table.toml" "$d/requests.jsonl" "$w"
(
  cd "$w"
  "$x" extensions --extension package --write-lock model.lock
  set -- memory select table.toml --requests requests.jsonl --macro model.toml --trust
  "$x" "$@"
  "$x" "$@" --select macro --out chosen
  "$x" "$@" --select macro --out chosen --check
)
```

读取 `chosen/selection.lock` 中的 `candidate.macro`，按 `top` 将 `mapped.v` 交给下游。Xumi 侧调试用同一目录的 `dual_port.xum`。二者端口一致，顶层名与内部存储结构不同。查看[资格范围和拒绝项](../../../docs/stage-149-macro.md)。

## 含故障和恢复的隔离复测

宿主另需 Python 3.11+、bubblewrap、用户命名空间、ldd 和 Debian x86-64 布局的 EDA 工具。宿主用 PATH 选取上述工具并映射到测试用的固定路径，验证环境不挂载 Python 和仓库。用现有命令重建任务和网表，不读取已有任务里的命令执行。

```sh
python3 -m experiments.stage149.macro target/release/xumi
```

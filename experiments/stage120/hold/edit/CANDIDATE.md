# 候选组命令
在仓库根执行 `source target/p38/env.sh`，`d` 指向本题目录。例：

```sh
python3 -m xumi_tools rtl_ip "$d/peak.xum" --rtl "$d/peak.v" --module peak -P W=6 --sim "$d/public.jsonl" --compiler target/engineering/base
```

Xumi 与外部模块共用 Xumi 端全部实参，端口和参数同名同类型。--sim 回放两端，首次采样需同步高复位。不传 --sim 仅检查接口与综合。JSON status=sampled 为通过，退出码 1 mismatch 的 first 含 sample（从一开始）、phase（before/after）、signal、expected、actual、view（rtl/synth）。退出码 2 error 为接口等错误或 Xumi 的 E_MISMATCH。

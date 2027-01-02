# 从本机验收包执行标准库工程

本入口从第 136 阶段沿用至今。重放第 136、142、143 和 156 阶段的原始结果分别用 `147caff2`、`75f7ce8e`、`1930cb20` 和 `2b786899` 对应的程序、脚本和库根。重建历史发行时，分别按 [1.0.0](../release/README.md)、[1.0.1](../patch_release/README.md)、[0.1.0 Alpha 1](../alpha/README.md#重建冻结版) 取原程序、库根和脚本。

当前从仓库根传入已经构建的程序，输出到仓库外的新目录。命令返回成功后，后续原生验收一律使用同一个 `kit/xumi`。

```sh
out=$(mktemp -d)
python3 -m experiments.stage136delivery \
  --compiler target/release/xumi --out "$out/default"
compiler="$out/default/kit/xumi"
"$compiler" catalog check --std --library-root "$out/default/kit/stdlib"
```

静态 ORC 另验，不覆盖默认程序：

```sh
python3 -m experiments.stage136delivery --static-orc \
  --compiler target/static-orc/x86_64-unknown-linux-gnu/release/xumi \
  --out "$out/orc"
```

宿主需要 Linux x86-64、Python 3.11+、可离线读取锁定依赖的 Cargo、bubblewrap、支持 `-A` 的 strace、Yosys、Icarus 和 vvp。静态版另需 readelf。验收工具不安装、发布或下载任何包。

## 包内能直接做什么

`kit/` 解自同目录的 `xumi-local-linux-x86_64.tar.gz`。程序由调用方提供；[试用步骤](START.md)只用包内程序和输入。请传入同一源码修订构建的程序，不能用版本号推断材料修订。重放许可切换前的包时使用原修订的打包器、程序和输入。

本机验收包随附 [NCRL 1.0 Draft 12](../../LICENSE)、[中文译本](../../LICENSE.zh-CN.md)和[适用范围](../../RIGHTS.md)。打包前检查三份文件的版本标识，解包后核对全文。此包不是完整的发行材料；分发二进制前须另按[许可核对步骤](../../docs/release-checklist.md#当前许可核对)提供对应源码及第三方材料。

- 归档前后核对全部字节和文件名，再核对解包内容及权限。标准库递归收录 55 份 Xumi 和 `stdlib/catalog.toml`。包括同名的 `std.queues.fifo` 与 `std.stream.fifo`，不打包试用库或旧工具。
- 清空环境、断网，不挂载 Python、隐式缓存或源码仓库。默认程序只加系统基础运行库，静态 ORC 不挂系统库。宿主用 `strace` 记录每条隔离命令的启动链，检查只执行 bubblewrap 和解包程序。
- 显式清单和标准根要给出相同的 7 库、40 个公开签名及 16 项类型样本。用 `std.stream.group_arbiter` 拒绝零路，改回五路后核对 `sint[17]` 载荷与逐路尾标。用 `std.stream.fifo` 测试非法深度 0，再以深度 5、`sint[17]` 核对输入、输出和计数器宽度。用 `std.stream.crossing` 拒绝深度 3，改回 2 后核对两端的类型、时钟与域。
- [14 个工程](../iteration/README.md#同一程序的合并验收)在隔离区内检查缺库拒绝、导入恢复、引脚、实例、逐拍输出和连续请求。宿主对实际生成的四种产物各做综合前后回放，每条路径核对 318 个观察时刻。静态 ORC 另查显式引擎、含 RAM 和双钟的轨迹、千实例回放的首错恢复。
- 普通版用解释器，静态版用 ORC，额外核对派发的 129 位与 512 位载荷。包内的 512 位向量沿用九拍握手，只改变载荷。V1 会话核对第 7 拍沿后最高位误差、6 拍正确前缀与复用计划后的恢复，结果单列在 `wide_dispatch`。

`report.json` 给出实际解包程序摘要、目录、按完整名称统计的组件、各工程结果和隔离调用次数；`exec.log` 只记录上述隔离命令，宿主侧 EDA 与后续[其他用户操作](../../docs/python-independence.md)分别验收。任何一步失败时先看诊断，修正输入后用新目录重试，避免复用半成品。

## 隔离启动记录的验收条件

[作业 164963344788](https://github.com/DreamZora/xumi/actions/runs/53268482475/job/164963344788)（`55653506`，strace 6.19）中，默认版报告 152 次调用，静态 ORC 在 `launches` 汇总时报 `incomplete process record`。原检查在记录为空或总行数为奇数时都报同一个错，作业没有归档 `exec.log`。无法从这次日志区分这两种情况或定位具体命令。以下判据独立于故障原因：

- 每次启动 strace 只允许依次成功执行宿主解析到的 `bwrap`、隔离区的 `/xumi` 各一次。即使测试预期 Xumi 返回非零，两次 `execve` 也必须成功。一次调用多出的记录不能补另一条命令的缺口。
- 只合并相邻、同一 PID、同一 `execve` 的未完行和恢复行。拒绝缺行、截断、乱序、跨 PID 拼接、失败调用、`execveat`、额外程序和无法解释的行。回归同时覆盖单行与拆行写法，不能以忽略不匹配的行消除错误。
- 用 `validation=physical-kits` 复验默认版和静态 ORC。逐次保留命令、原始记录和判错信息，按实测调用统计 `isolated_invocations`，沿用既有退出码、标准输出和错误输出检查。新的复测只证明对应修订，不倒推原作业的成败原因。

### 定位一次调用

[回归用例](test_trace.py)由 [accept-kit.sh](../../.github/tests/accept-kit.sh) 在构建前执行。解包验收在宿主写入 `exec.jsonl`，每行是一条隔离命令。按 `offset` 对照 `exec.log` 中的字节位置；`args` 是命令参数，`status` 是进程退出码，`raw` 保留本次 strace 原文。启动链异常时查 `error`，即使本次没有写入任何记录也会留下一行。汇总时核对各段是否连续、与原文相符且覆盖全文件。

在 `physical-kits` 的 `paired-physical-kits-*` 附件中读取 `exec-default.jsonl` 或 `exec-static-orc.jsonl`。例如复查静态版的失败命令：

```sh
jq -c 'select(.error) | {offset,args,status,error,raw}' exec-static-orc.jsonl
```

旧版只有 `exec.log` 时，可核对启动链及其顺序，但无法还原每条命令的边界。

### 逐次追踪复验 · 53271307621

[Actions 53271307621](https://github.com/DreamZora/xumi/actions/runs/53271307621/job/164972353487) 使用 [`10315696`](../through197/kits/evidence/53271307621/revision.txt)。两套验收包各覆盖 40 个公开组件和 14 个工程，调用记录与各自的 `isolated_invocations` 一致。

| 解包程序 | 隔离调用 | 退出码 0 | 按预期返回 1 | 启动链异常 |
| --- | ---: | ---: | ---: | ---: |
| [普通版](../through197/kits/evidence/53271307621/kit-default.json) · [原始记录](../through197/kits/evidence/53271307621/exec-default.jsonl.xz) | 152 | 134 | 18 | 0 |
| [静态 ORC](../through197/kits/evidence/53271307621/kit-static-orc.json) · [原始记录](../through197/kits/evidence/53271307621/exec-static-orc.jsonl.xz) | 167 | 148 | 19 | 0 |

319 次调用各执行一次 `/usr/bin/bwrap` 和一次 `/xumi`。退出码 1 属于预期拒绝或故障检测，两个程序均已成功启动。本次实测没有拆行，拆行仅由格式回归覆盖。旧作业未保留原始记录，仍不能确定当时为何报错。

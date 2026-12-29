# 开发版工程功能验收

## 实跑前登记

按[统一构建记录](../build.json)核对 A、B 的实际源码及静态程序。A 是按原修订重建的 RC2，B 是当前开发版。下列任务复用既有夹具与独立预期，功能复测与正式计时错开。所有编译和回放均使用指定程序，原始工程及锁不变。

- [联合功能](../../stage86combined/README.md)包括 A、B 的 96 步跨快照与故障恢复、B 的 R6c/N4b 初建和 11 步编辑，另用 B 实跑 SerialPort 多包编辑、三种编辑器模式及四格式数字硬件。原工程、修改版及服务位关闭三条轨迹各 10,101 拍。按 A、B、A、B 在相同缓存中切换两份快照，分别检查锁、每个包的缓存键、产物与真实程序身份。96 步与[混合重放](../replay/README.md)的控制使用同一输入，不重复计作新覆盖。
- B 复跑 [34 步故障回退和 25 步晚到子树](../../stage86latef/README.md)、[150 次覆盖与 10 步批量改名](../../stage86revision/README.md)。逐步核对常驻与全新进程回复，保留错锁、失败写锁和修复后的构建。用 [PipeAdd](../../stage86editor/README.md) 的 18 步重放未保存私有叶，区分权限、整机与分包首错。
- B 执行 [2,225 步长会话](../../stage87long/README.md)，逐条对照冷建和独立预期。另在独立程序文件上再跑一遍常驻段，分开看两组同位置私有页和描述符变化。第 101 轮相对第 11 轮私有页增幅超过 10% 或描述符增加要复核。不能从总页数推断对象存活或长期内存上界。
- [15 档宽图和 27 步预算](../../stage86bounded/README.md)沿用原始输入与判据。A、同版重复 R 和 B 的进程峰值逐档报告，B 超过同档两份原版较大值的 1.10 倍则保留风险。对照相同预算和顺序下的程序回复，不从无插桩版本推断内部构造次数或实际淘汰顺序。

原有的代码探针、独立作答和硬件记录只提供背景与核对依据。这里不计时，不评估 ORC、器件实现、STA 或发布条件。

## 从仓库根复核

以下用 Python 3.14 离线复算[记录](results.json.gz)，不启动编译器或仿真器。第一条命令分别列出宽图和长会话的内存风险。测试还会调换冷热回复、遗漏子树、破坏锁、跨程序复用缓存键或替换硬件轨迹，检查这些差异能否被拒绝。

```sh
python3 -m experiments.integration.projects
python3 -m unittest discover -s experiments/integration/projects -t .
```

实跑用 Linux x86-64、可读的 procfs、可执行的临时目录、readelf、Rust 1.99、离线 Cargo 依赖、Icarus 12.0（含 vvp）与 Yosys 0.52。先按[统一入口](../build.py)构建一次，也可直接用已有的同一对静态程序及源码目录。为归档选择不存在的文件。逻辑 CPU 可按主机调整。

```sh
python3 -m experiments.integration.build target/projects-build
taskset -c 22-25 python3 -m experiments.integration.projects \
  --work target/projects-build --out target/projects-new.json.gz
python3 -m experiments.integration.projects --out target/projects-new.json.gz
```

采集前后检查两棵源码树、工具链、两个程序和 Python 工具。归档按步骤保留热建与冷建回复的摘要。批量编辑按整条有序字节流取摘要，PipeAdd 和跨系统任务按已有报告格式去掉临时目录等环境差异后记录摘要。长会话另外保留请求、文件集和两份回复的指纹、每次进程采样及副本的文件身份。宽图保留完整回复及逐步读数。SerialPort 保留切换记录、硬件映射、输出与轨迹摘要和单元数。重跑时按同样的功能判据与内存阈值复核，PID、inode 及页数可变。具体结果见[工程验证](../../../docs/project-validation.md)。

## 追查共享程序映射（实跑前登记）

在同一文件系统取两份字节相同、inode 不同的 B 副本。主进程按长会话的前 25 步完成首轮修复，保持阻塞于标准输入，直到所有采样结束才关闭。依次记录独处、同 inode 对照进程完成同一轮、对照退出、另一 inode 对照完成同一轮、对照退出。每个对照均在单独工程目录执行。核对同一 PID、启动时间、描述符、RSS、请求、源码和逐步回复。每次读 `smaps` 和 `smaps_rollup`，按实际程序设备号及 inode 区分只读及可写映射，另看堆及所有映射的匿名页。期望仅同 inode 共存时，私有页降幅与程序只读映射转为共享的页数相同，PSS 下降，RSS、堆和匿名页不变。退出后应恢复，另一个 inode 应无影响。不据此回填原配对组缺失的分项。

首条命令缺少 Rust 环境，尚未启动程序。补齐 PATH 后[首次采集](unclassified.json.gz)未分出程序映射。本机 Btrfs 子卷中，`stat` 与 `smaps` 可能显示不同设备号。保持进程间的设备号及 inode 比较不变，改按 `/proc/PID/exe` 的绝对路径归类映射，再完整采集一次。[正式记录](mappings.json)五次的私有页、私有脏页、PSS 和 RSS 均与首次采集相同。首次采集缺项，离线复核应拒绝。

以下先离线复核，再在独立窗口用已构建的程序重新采集。需要读取本进程所启动子进程的 `syscall`、`smaps` 和 `smaps_rollup`。实跑使用逻辑 CPU 4～7。

```sh
python3 -m experiments.integration.projects.mappings
taskset -c 4-7 python3 -m experiments.integration.projects.mappings \
  --work target/projects-build --out target/projects-mappings.json
```

## 更改 release 配置后复验

修订 `61333101` 使用[另一份构建记录](../production.json)。按上述全部输入、预期、交错顺序及阈值复测，保留原档。配对会话仍与其他进程共用实际程序文件，独立会话及定向映射对照各用新副本。两个复核入口加 `--production` 选择本次构建与对应归档。重新采集时使用 `python3 -m experiments.integration.build --production target/production` 构建的新目录，另传 `--work target/production --out target/new-projects.json.gz` 或映射复核的 `--work target/production --out target/new-mappings.json`。本次实跑使用逻辑 CPU 4、5、8、9。

从仓库根复核[工程与长会话](production/results.json.gz)和[独立映射](production/mappings.json)。默认入口仍读取更改配置前的记录。测试检查两套归档不可互换，并逐步对照长会话输入与回复，核对未保存的编辑、错锁以及四格式硬件记录。

```sh
python3 -m experiments.integration.projects --production
python3 -m experiments.integration.projects.mappings --production
python3 -m unittest discover -s experiments/integration/projects -t .
```

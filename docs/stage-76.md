# 76　升级与回退

## 操作顺序

1. 分目录安装已验明的预览版和候选版，保留旧程序、完整工程、用户库、镜像、依赖与扩展目录、两类锁和原始激励。记录实际程序摘要，按[交付要求](release-checklist.md#一份候选怎样认定)核验包的外部来源。版本号不区分同版重建的不同程序。
2. 用旧版在原工程副本上记录签名、四种输出、仿真、错误包和映射。把工程复制到新路径并显式改用候选程序，先验旧锁。遇到 `E_LOCK`，按诊断核对输入身份，先找回正确的依赖或镜像。若确实需要改依赖，在新目录生成新锁并审查差异，保留原件。遇到 `E_LIBRARY`，检查是否给同一逻辑键指定了两个候选文件。
3. 用候选包同配置新建，比较锁、行为与产物。诊断或输出有未说明的变化时，停止切换，保留原始失败。回退时换回旧程序和原工程副本，再以旧锁核对输入。不要把候选目录里新生成的锁覆盖到旧工程中。
4. 错误包绑定生成时的编译器版本。保留产生它的原程序。跨版本运行出现 `E_BUNDLE` 时先用原程序重现，再从原项目和原请求重新采集新版错误包。不要修改旧包中的版本号。下例在[四组复测](#从仓库根复测)后演示，`record` 为绝对路径。

```sh
(
  cd "$record/baseline/工程 A"
  "$record/saved-xdl" --replay-bundle ../bundle.json --verify-files
)
(
  cd "$record/upgrade/工程 A"
  "$candidate/kit/xdl" --session-v1 < ../calls/capture/stdin
)
```

第一条复现错误时返回 0。第二条重新触发错误，返回 1，V1 回复包含 `bundle`。本例核对首差、诊断坐标、完整请求、内嵌文件、库候选及已通过前缀，版本字段单列。工具按当前版本验证快照。遇到 `E_STALE` 先核查现场文件与快照，不能把离线复现当成现场未变的证据。

## 怎样处理迁移差异

- [73 新增的引脚坐标](stage-73.md)随 `--emit binding` 的实例提供。旧的 `connections` 用于逻辑 RTL，新字段 `bound_connections` 指向绑定后的双 RTL。读取物理坐标前先确认字段存在，缺失时保留逻辑视图。两种视图不能混用。绑定报告中的外部源路径是绝对路径，搬迁后先确认五个外部源的身份与摘要，再仅对这些路径去掉本次工程前缀。报告原件随复测目录保留。
- 构建缓存按实际程序摘要隔离。缓存复用只说明命中了相同输入。每组均另跑干净构建，对照产物，失败后再核对锁与恢复结果。
- 核对所有公开组件的默认签名与源文件，不据此扩展[第 75 阶段的库合同](../experiments/stage75/contracts.md)。本次逐位宽的行为范围是单槽已知输入，外加一条显式时钟轨迹。显式扩展的 `lab` 目标核对逻辑仿真、绑定输出和位置，未调用物理模型。未启用可选 ORC。
- 修改工程副本、套用旧锁、故意触发错误后重跑属于本实验的恢复步骤。程序没有自动更新器。外部任务由 Python 监护工具执行，故障为受控注入。不能由子进程收到 SIGSEGV 推断[历史 vvp 崩溃](vvp-fault.md)的原因。

## 从仓库根复测

先按[安装判据](../experiments/stage72/README.md)准备两个外包。设置 `preview` 和 `candidate` 为分别含 `kit/xdl` 的绝对目录。需要 Python 3.11+、Linux x86-64、procfs、GNU readelf 和无特权用户，写入保护实验依靠文件权限生效。

```sh
python3 -m unittest discover -s experiments/stage76 -t .
record=$(mktemp -d)
python3 -m experiments.stage76 --old "$preview/kit/xdl" --compiler "$candidate/kit/xdl" --out "$record"
python3 -m experiments.stage76.audit "$record"
```

[复测入口与输出清单](../experiments/stage76/README.md)说明原始命令、诊断和逐项结果的位置。离线核对只读取本地记录。正常运行需要经外部校验的原包，工具不会根据版号下载任何依赖。

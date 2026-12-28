# 84　本地交付复核与正式版条件

**本次复核对象为 Linux x86-64 的 1.0.0-rc.2。** 发行通道仍为 `release-candidate`。这份记录只签收本地构建的身份和物料，功能结论由[第二候选验收](release-checklist.md#83-第二候选的增量验收)单独给出。未创建版本标签或上传归档。

## 从冻结修订独立重建

在[两份构建](stage-83build.md)之外，另做一次完整离线打包。使用 `git clone --no-local`，检出下表修订，清除开发版 XDL、Python 模块和 Cargo 目标目录的环境覆盖，启用 Cargo 离线模式。使用与候选相同的可信工具链和本机已缓存依赖。核对外包、内包、安装树、声明、隔离记录和 35 条命令。另用[链接图](stage-84bom.md)核对实际进入程序的运行库。

| 项目 | SHA-256 |
| --- | --- |
| 源码提交 | `4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11` |
| 本地交付包 | `ba97041182bf5eb2cf66bbdc23b7fb7039232237729225bb04fae39a0a318641` |
| 包内静态程序 | `d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168` |
| [独立重建记录](../experiments/stage84/rebuild.json) | `1581744cd33f907f4354e49b0179b6deb3665bbfd6152348add679cbe6cc43c7` |

三份外包逐字节一致，安装的 124 个文件均吻合。核验拒绝被替换的包，即使同目录的校验和文件也跟着改写。获得外部包时仍需从独立可信来源确认摘要。

```sh
python3 -m unittest discover -s experiments/stage84 -t .
python3 -m experiments.stage84 --dist target/p83build/one/dist --check
work=$(mktemp -d)
python3 -m experiments.stage84 --rebuild "$work/candidate" --check
```

## 正式版仍需决定的事项

- 维护者确认项目许可、第三方材料的分发范围和对外发布决定。[物料审计](stage-84bom.md)列出本地材料与缺口，不在包中替项目指定许可。
- 拟发布源码需另行固定正式版本、支持清单、兼容范围、已知限制和回退方法。修改版本也会改变程序身份、错误包兼容性和随包清单。用新修订重新构建，复验变化项、全部必测项和发行物本身，另行签收。
- 继续按[目标能力](target-extensions.md)区分数字回放、路径估计与物理签核。尚未测得的器件行为不进入支持范围。保留旧版程序、源码、工具、镜像、锁和工程副本供回退。

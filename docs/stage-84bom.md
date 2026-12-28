# 第 84 阶段交付物料与来源核验

本项为[本地候选验收](release-checklist.md)准备可复核的文件、构建输入和声明材料。检查对象为 Linux x86-64 静态工程包。ORC、动态版、编辑器、外部综合与时序工具、器件库及开发固件另行管理。正式交付物改变时，要重新构建、取证和验收。本记录不授予许可，不创建标签，也不执行分发。

## 确认包内实际内容

1. 从包外指定完整 Git 修订和归档 SHA-256。按[第 72 阶段](../experiments/stage72/__init__.py)验证两层归档、成员、校验表和版本，再核对解包后的每份文件、目录、内容及文件权限。拒绝符号链接、多件和缺件。说明、示例、库及本地扩展逐份对照提交中的原文。另查特性、Cargo.lock 和 ELF，确认静态程序没有动态解释器或 NEEDED 项。
2. 从同一修订提取源码，离线重算此目标的 Cargo 依赖和上游许可声明。每份 .crate 先与锁内校验值比较，再逐文件核对解开的本地缓存。按文件名收集 LICENSE、COPYRIGHT、COPYING、NOTICE 等文本，保留原文和来源。此方法不能发现全部源码内的单独声明。
3. 在临时目录重新静态编译，保留 Cargo 的实际产物列表。通过临时 cc 驱动给最终链接附加 LLD 的 `-Map` 选项。重建程序与解包程序逐字节一致后才使用链接图。按产物的完整路径关联 Cargo 包、Rust 工具链和系统库。对照安装的 Rust 运行库文档和 dpkg 提供的系统软件包、版本及版权材料。
4. 输出的 `inventory.json` 记录每件交付物及材料的 SHA-256、程序与工具身份、依赖、系统和 Rust 运行库。链接图摘要计算前只将临时构建目录和 Rust 系统根替换为固定占位。完整 `cargo.jsonl`、`link.map` 和 `materials/` 留在本地，含本机路径或第三方材料。仓库只存清单和摘要。

`artifacts` 里 host 表示有宿主产物，例如构建脚本或过程宏。target 表示有目标产物。两者可能同时出现。`sections` 是 LLD 输出中能归到这个输入的非空段数。零个可归属段不能排除泛型实例化、内联、代码生成或合并产生的贡献。该计数也不能用来划分二进制字节数或裁减需要复核的依赖。工具链里的同名库与项目直接使用的 crate 分开计数。

## RC2 的独立复核

以[两份构建回执](../experiments/stage83build/rc2/results.json)相同的修订和外包为输入，在新临时目录离线编译并取图。重建的静态程序与第一份解包程序逐字节相同。[RC2 物料表](../experiments/stage84bom/rc2.json)与两份回执、交叉报告、全部文件哈希及本地材料一致。这是在候选程序上完成的发布准备项，正式版尚未签收。

| 对象 | SHA-256 |
| --- | --- |
| 静态程序 | `d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168` |
| 规范化链接图 | `0f90bbe80771e2674e2195d8c904c998fa8d81699ae1e3e49e7bca88317334d8` |
| 物料表 | `606086c7a6e3ea8a58ad9812879aa99b05412740dfe6080ee35a425ebcd35a4b` |

两个候选的 124 个交付路径相同。变化的 8 份是程序、XMaskMerge、内外两份清单和 START、SUPPORT、CHANGES、LIBRARIES 四份说明。37 个第三方 Cargo 条目、13 份 Rust 运行库和 8 个系统输入的来源与身份均未变。94 份本地材料逐件摘要相同。链接图中 xdl 的非空输入段由 7,739 增至 7,778，serde_json 由 436 增至 441，libstd 由 1,181 增至 1,185。须按各自程序复核链接结果，即使依赖版本相同。

## RC1 参照

[实际清单](../experiments/stage84bom/rc1.json)的 SHA-256 为 `2fb3b11315513cf6434904e2a0b7798b2bef7736bb52190d74b97514fff4ae27`。核对[原始交付记录](stage-77.md)的 124 个文件。首次试验在冻结源码副本取图，随后正式脚本在独立临时目录从 Git 归档取图。两次静态程序均与原包相同，规范化链接图摘要均为 `743db8ddb995185ab10817d6f9950eaabcb0c218c5cbae8360666f358210e195`。

- 37 个第三方 Cargo 条目中，29 个生成目标产物，其中 14 个能直接定位到非空输入段。另有 6 个仅生成宿主产物，errno 和 libc 两个 crate 没有对应编译产物。系统 C 运行库的静态归档另有真实链接证据。
- 除项目 crate 外，还定位到 13 份 Rust 工具链归档和 8 个系统输入。后者分别来自 `libc6-dev:amd64` 2.43-2ubuntu2.9 和 `libgcc-15-dev:amd64` 15.2.0-16ubuntu1，含启动对象、libc、libm、libgcc 及异常处理部分。
- 收集 79 份 crate 材料、13 份 Rust 运行库文档及许可文本、2 份系统软件包版权材料。保留原始声明中的组合条件，如 unicode-ident 中的 Unicode-3.0。

## 从仓库根复查

离线归档检查用 Python 3.11+。它将物料表与独立候选回执的程序、完整文件集及依赖声明相互核对。只有新建输出并执行完整取证才能复查实际链接过程。

```sh
python3 -m unittest discover -s experiments/stage84bom -t .
python3 -m experiments.stage84bom.review experiments/stage84bom/rc2.json experiments/stage83build/rc2
python3 -m experiments.stage84bom.review experiments/stage84bom/rc1.json experiments/stage77/rc1
```

完整取证要求可信修订、按[候选步骤](stage-77.md)生成的原始 dist 目录、对应的 Rust 工具链与离线 Cargo 缓存、GNU readelf、cc、LLD、dpkg 和已安装的版权材料。使用支持 tar 数据过滤的 Python。保留原始输出，在新目录复测。切换工具链、目标或发行版时另建基线。

```sh
set -eu
out=$(mktemp -d)/rc2
python3 -m experiments.stage84bom \
  --dist target/p83build/one/dist \
  --revision 4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11 \
  --archive-sha256 ba97041182bf5eb2cf66bbdc23b7fb7039232237729225bb04fae39a0a318641 \
  --out "$out" --compare experiments/stage84bom/rc2.json
python3 -m experiments.stage84bom.review experiments/stage84bom/rc2.json \
  experiments/stage83build/rc2 --materials "$out/materials"

out=$(mktemp -d)/rc1
python3 -m experiments.stage84bom \
  --dist target/deliver/rc/dist \
  --revision ef9672ee2ea4bc830055faf1f48d13fc9f275b70bc3a4a0076bc79f4e9865007 \
  --archive-sha256 f6b23ced0a4b92ebcce795ae4a98530486a2e3d0b1d59f021c083339f1322b42 \
  --out "$out" --compare experiments/stage84bom/rc1.json
python3 -m experiments.stage84bom.review experiments/stage84bom/rc1.json \
  experiments/stage77/rc1 --materials "$out/materials"
```

## 公开分发前需另行确认

- 项目整体许可及其对程序、标准库、说明、示例与扩展的适用范围。两个候选的源码根目录及 Cargo 清单均没有给出整体许可。仓库其他目录的上游许可证只在相应范围内单列。
- 结合实际分发形式逐项复核第三方声明、告知材料、源码来源、静态运行库和重新链接等安排。此次只保留审查输入，未替项目选择许可或裁定所需条款，也没有把这些材料加入候选包。
- 若决定将其他工具、器件数据或验证样例随包提供，要重新确认其来源、版本及分发范围。新增材料后外包摘要会变化，须按实际发布修订再验。项目发布决定仍需单独确认。

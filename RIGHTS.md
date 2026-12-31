# Xumi · 许可范围 / License scope

```text
Copyright (c) 2026 DreamZora
SPDX-License-Identifier: LicenseRef-NCRL-1.0-draft.12
Licensed under NCRL 1.0 — Draft 12. See LICENSE, especially sections 7–10 and 18–22.
No platform training permission by default. See LICENSE section 21.
Text and data mining rights reserved, subject to LICENSE and applicable law.
```

**DreamZora 对本修订中有权许可的 Xumi 自有材料采用 [NCRL 1.0 第 12 号草案](LICENSE)。** [中文译本](LICENSE.zh-CN.md)供参考，以英文正文为准。未选用任何附约，包括第 7(e) 条的内部运营豁免。上游来源固定为 [DreamZora/NCRL 的这一提交](https://github.com/DreamZora/NCRL/tree/31d1a3d49148aaeb01c536bde160649d9160234ec89776e66b52edf13a4cadff)，不自动换版。

**DreamZora licenses the Xumi materials it controls in this revision under [NCRL 1.0 — Draft 12](LICENSE).** The English text controls. No Schedule is elected, including the internal exception in §7(e). The upstream revision linked above is fixed; later drafts do not automatically apply.

## 适用版本 / Revisions

自 2026-12-30 首次同时引入本声明和根目录 `LICENSE` 的提交（当时名为 XDL）起，适用于该快照及继续随附本声明的修订。切换前的最后一个提交为 `bf9b3450df5c8ca2991f060968d9e4ad00a17df5d533ef52c98c067edfb511d2`。用完整源码提交和随附声明识别版本，不能仅凭 `xumi --version` 判断。

This notice applies from the first commit (then named XDL) adding it and the root `LICENSE` on 2026-12-30, and to subsequent revisions carrying it. The commit above is its immediate predecessor. Identify a build by its source revision and accompanying notices, not the version string alone.

旧私有声明不是本修订的备选许可。此前交付的副本（包括 `v1.0.0` 和 `v1.0.1`）按当时的有效授权处理。本次变更既不扩大也不撤销独立有效的既有权利。仓库访问权限与取得副本后的许可权利分开判断。

The former private terms are not an alternative license for this revision. Earlier deliveries, including `v1.0.0` and `v1.0.1`, retain their original terms. This change neither expands nor revokes independently valid prior grants. Repository access is distinct from rights in a copy.

## 材料清单 / Materials

| 路径 / Paths | Xumi 自有部分 / Xumi-owned portions |
| --- | --- |
| `Cargo.toml`, `Cargo.lock`, `build.rs`, `src/`, `xumi_tools/` | 编译器、解释器、工具与构建配置 / Compiler, interpreter, tools and build configuration |
| `stdlib/`, `extensions/`, `examples/` | 库、扩展和示例 / Libraries, extensions and examples |
| `tests/`, `experiments/` | 测试、实验、基准及自有数据 / Tests, experiments, benchmarks and project data |
| `docs/`, `.agents/`, 其余根文件 / other root files | 文档、技能与项目材料 / Documentation, skills and project materials |

相同范围适用于由这些源码构建的 Xumi 程序中相应的自有部分。独立输入、设计和普通编译产物不会仅因使用 Xumi 而适用 NCRL；含受保护材料的部分及训练用途须另按许可正文判断。

The same scope applies to the corresponding Xumi portions of builds from these sources. Using Xumi alone does not place independent inputs, designs or ordinary output under NCRL. Protected material contained in output and training uses are subject to their applicable terms.

## 第三方与例外 / Third-party material and exceptions

第三方材料、上游许可文本及译本保留各自声明和条款，不因位于上述路径而重新许可。特别包括：

Third-party materials, upstream license texts and translations retain their own notices and terms irrespective of location. These include:

- [Xmake 集成](integrations/xmake/README.md)沿用原插件的 [Apache-2.0](integrations/xmake/LICENSE) 及[随附声明](integrations/xmake/NOTICE) / The Xmake integration retains the original addon license and notices.
- `docs/badges/*.svg` 中的 GitHub Octicons 及 `examples/tiny_tpu/LICENSE.tiny-tpu` 所涉材料 / GitHub Octicons and the materials covered by the tiny-tpu notice (MIT).
- `experiments/stage53db/up5k.patch`、`extensions/ice40/product/nextpnr/up5k.patch`、`experiments/n5/overlay.py` 等文件中的上游片段，以及外部 IP、设备数据、模型与测试材料 / Upstream excerpts in patches and overlays, external IP, device data, models and test materials.
- Cargo 依赖、Rust 及系统运行库、LLVM、外部 EDA 工具与另行取得的上游工程 / Dependencies, runtimes, LLVM, external EDA tools and separately obtained upstream projects.

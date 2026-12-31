# 工程清单中的存储镜像

## 验收前登记

在 `0c6e7f3` 的[三层工程](../stage26cpu/workspace.py)中，CODE、DATA 要在清单外再传入。给 [Rom](../../examples/storage/rom.xum) 的最小清单加 `[images]` 和 `CODE = "rom.hex"`，运行 `python3 -m xumi_tools project xumi.toml --compiler target/release/xumi --write-lock` 在读取镜像前就报 `E_MANIFEST`，未知字段 images。旧 Rust 程序 `5315edc0` 直接传 `--image` 已能检查五拍。

1. 相对路径从声明清单解析，使用现有 Rust hex 输入语义。包声明自己的镜像，依赖的镜像向上合并，不能靠父包补全缺失输入。同名异源、异名同文件、链接别名、与其他输入重叠必须拒绝，允许共享同一绑定。
2. 在复制隔离前后比较路径、内容、逻辑名和锁。根与依赖镜像都锁定，覆盖只换文件、只改内容、合法重锁、旧锁、坏字、缺件和撤销。失败不能发布锁或缓存。同样的老工程不增加字段。
3. 逐项核对直接编译、工程命令、含测试的子包及组合顶层。资源工具检查实际镜像摘要，时序核对可用的导出与不支持的目标边界。保持此前 HDL、镜像格式和裸命令行不变。

## 验收记录

[使用方法和边界](../../docs/stage-31b.md)列出 14 项回归、三字 ROM、资源与时序核查结果。另有[未保存修改](../../docs/stage-31-editor.md)和[R8 整机](../../docs/stage-31-r8.md)的独立验证。

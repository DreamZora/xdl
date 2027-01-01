# RTL 与映射联合生成：先确定要交付哪些文件

## 调研与验收约定

基线：`6bfcc02b7a6b3b8ccc0cfb71ab73f1e8dd6edc8b6db02762ebb7fd57ebc2be04`。以下是对代码路径的分析，不是计时结果。

[原固定导出](../src/commands/export/mod.rs)先取一份 RTL，再请求双格式映射；[原 V1](../src/session/v1.rs)逐项调用后端。普通文本缓存没有位置，映射生成器必须再走一遍写入过程。原 `netmap` 还先建立 `map` 再添加两套网表坐标。原始冷构建中，每个特化的后端调用数如下：

| 请求 | 基线 | 目标 |
| --- | ---: | ---: |
| 只取 SV | 1 | 1，不记录位置 |
| 固定 SV 导出（含双格式映射） | 3 | 2 |
| V1 同取 sv、v、map | 4 | 2 |
| V1 四种文本及 map、netmap | 10 | 4 |
| 核验 netmap 和全部四个磁盘文件 | 8 | 4，仍逐字节读取文件 |
| 单目标 RTL 及其映射 | 无对应接口 | 1，另立格式 |

- [CIRCT ExportVerilog](https://github.com/llvm/circt/blob/main/lib/Conversion/ExportVerilog/ExportVerilog.cpp) 在装配独立输出片段时用 `lineOffset` 修正位置；[ECMA-426 第 10 节](https://tc39.es/ecma426/#sec-index-source-map) 同样把局部映射与拼接偏移分开。Xumi 可以复用模块内坐标，不能缓存旧整文件的行号。
- [Veryl 的生成器](https://github.com/veryl-lang/veryl/blob/master/crates/emitter/src/emitter.rs)可在生成时记录源与目标位置。Xumi 已有这一能力，保留写入点记录与字节列语义；不从注释反推，不在仿真热循环或普通文本输出中收集位置。
- 不裁剪既有映射，不把 `netmap` 删掉 `netlists` 后当成 `map`。两级网表还会改写定义、信号和引脚表。固定导出保留两种语言的坐标，参数化 SV 的独立来源表不变。物理替换的叶、改名和改线后的调用者不能复用原逻辑文本。

## 如何判断改动有效

在 GitHub Actions 用同一 Rust 版本、配置和输入，按[配对协议](../experiments/rtl_map/README.md)比较冷 CLI、常驻首次、热请求、编辑和峰值内存。旧入口产物要与基线一致，新增单格式输出与原语言的 RTL 和位置逐一核对。用调用计数区分消除渲染和仅仅返回相同内容。运行位置回读、篡改拒绝、恢复及硬件对照；旧版拒绝的残缺双格式映射仍必须拒绝。分开报告调用次数、墙钟和内存；只有两窗同方向且超过同版干扰才说明趋势。

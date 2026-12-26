# 8b 前置 · MCU 访存基准

从 [R4c](../../mcu/README.md) 与 [R6a.2](../../interrupts/README.md) 的固件和原整机模型提取参考输入。目标是让迁移前后使用相同镜像、请求和逐次读值，并完整核对 1 KiB RAM。[系统迁移](../../../docs/rv32-plan.md)仍需替换硬件存储后重跑整机、引擎和综合检查。这里仅验证 Python 参考和可交给其他实现的输入。

## 复现

从仓库根执行，默认只需 Python 3.10+ 标准库。单测含 10 组导出回读和故障测试。运行模块打印摘要，传入 `--export` 可另存重放输入。

```sh
python3 -m unittest experiments.stage8b.mcu.test_mcu
python3 -m experiments.stage8b.mcu
mkdir -p target/stage8b
python3 -m experiments.stage8b.mcu --export target/stage8b/mcu.json
```

默认用两组原有的独立审阅机器字。加 `--build` 在临时目录里重新汇编、链接并审核 ELF，需支持 RV32I 和 Zicsr 的 Clang、`ld.lld-21` 或 `ld.lld`、`llvm-objcopy`、`llvm-objdump`、`llvm-readelf`、`llvm-nm`。两种路径均查原始汇编、链接脚本、二进制镜像、入口和地址、逐拍向量的摘要或数值，对照 [R4c 归档](../../../docs/measurements/mcu-r4c.json)和 [R6a.2 归档](../../../docs/measurements/rv32-r6a2.json)。LLVM 21.1.8 实测两份导出逐字节相同。

```sh
python3 -m experiments.stage8b.mcu --build --export target/stage8b/rebuilt.json
cmp target/stage8b/mcu.json target/stage8b/rebuilt.json
```

## 输入与判据

`golden("r4c", "full")` 生成单个不可变案例。沿用原 AXI 检查器，按复位切分，计入沿前握手成功且下一拍完成的存储请求。检查 AW 和 W 在本负载同拍握手。`replay(case)` 逐字读小端数据，将每个写选通位展开成 8 位后合并，独立于原整机的逐字节写实现。可传 `rom=`、`ram=`、`final=` 对照候选的两份初值和 RAM 末态，逐字节报出首个错误地址。

- ROM 从 `0x80000000` 开始，镜像尾部显式补零至 1,024 字节。RAM 从 `0x80000400` 开始，初值是独立的 1,024 个零字节。仅外设页由 `0x1000` 迁至 `0x2000`。两块存储都要求对齐、窗口内访问。
- R4c 写入并读回次字 `0x321`，最后写退出字 1，剩余 1,016 字节禁止写。看门狗在第 476 拍触发复位，屏蔽同拍取指。重放保留数组，第 481 拍从 ROM 首字重新取指。重启后先覆盖次字再读取，单靠该固件无法检出复位清空 RAM，须另做跨复位保持测试。
- R6a.2 首字退出码 1，后接五对原因与 ID，分别为 `(11,1) (11,2) (11,2) (3,0) (7,0)`，再接 RX 字 `0x5a`。余下 976 字节禁止写。另查实际写顺序，先 RX，再写五对日志，最后退出。漏写零 ID 或值为零的字节，即使末态相同也拒绝。
- R4c 第二主机每次启动读另一页得到 DECERR，读页内空洞和窄写 PWM 均得到 SLVERR。错误读回零。它们和成功的外设访问均不进入 ROM/RAM 事件。固件的 RAM 写选通全是 `0xf`。末字部分写、越界、未对齐、ROM 写、保护区零写、旧镜像、截短镜像和漏选通另用测试验证，分开计数。

| 阶段 | 配置 | 拍数 | ROM 读 | RAM 读 | RAM 写 | 第二主机错误 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| r4c | basic、full、moved、reboot、scale、scale_plus | 8,233 | 642 | 7 | 13 | 21 |
| r6a2 | irq、moved、poll、poll_moved | 6,926 | 652 | 0 | 48 | 0 |
| 合计 | 10 组 | 15,159 | 1,294 | 7 | 61 | 21 |

## 导出格式

JSON 顶层为数组，每项含 `stage`、`profile`、`rom`、`ram`、`final`、`resets`、`events`。三份镜像均按地址递增编码为 2,048 个十六进制字符。`resets` 是从 1 起算的复位采样拍号数组。`events` 仅保留 1,362 笔存储事务。每项的 `sample` 是原始请求采样拍号，`memory` 为 `rom` 或 `ram`，`offset` 为窗口内字节偏移，`write` 为布尔值，`mask` 为四位字节选通，最低位对应最低地址，读为 0。`data` 是 32 位无符号写入值或预期读值。

当前导出 SHA-256 为 `aa8de4dc3ddb1a32a2ef2f5a2817b0d4784bf5c21dc41b065e7fe48c93eeb3c0`。文件在本地生成，无需提交整份轨迹。

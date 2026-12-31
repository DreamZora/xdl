# 第 94 阶段：Xumi 基线与原生重放

从仓库根运行。基线是 `728c782b` 的默认特性开发版，不能用同版本号 1.0.1 的发行包替代。[构建脚本](setup.sh)从该修订同时提取编译器、锁文件、六组件库和历史调用例。工具和产物都在 `target/stage94/xumi` 下。

```sh
bash experiments/stage94/xumi/setup.sh
out=target/stage94/xumi/out
sh experiments/stage94/xumi/build.sh "$out"
python3 -m experiments.stage94.xumi.native
for suffix in .sv .v .il .gates.il; do
    python3 -m experiments.stage94.check "$out" --suffix "$suffix" --synth || exit 1
done
```

第 103 阶段换程序时先 `export XUMI94=/绝对路径/xumi`，另选空输出目录，从 `build.sh` 继续。导出四路和原生检查使用同一个 `XUMI94`。单独导出只需要 Xumi、shell 和指定的输入。Python 负责运行[独立预期](../spec.py)和比较轨迹。

## 环境与离线准备

实测 Linux x86_64，glibc 2.43，GCC 15.2.0，Git 2.53.0，GNU tar 1.35，rustc 1.99.0（b940084d7），Cargo 1.99.0（5f94df478），Python 3.14.4。公共后端使用 Icarus Verilog 12.0 和 Yosys 0.52。构建二进制只需前述 Rust 工具链、系统链接器和锁定的 crate。已缓存依赖时可直接离线运行上面的命令。首次准备可在联网的同平台执行：

```sh
rustup toolchain install 1.99.0 --profile minimal
export RUSTUP_TOOLCHAIN=1.99.0
base=target/stage94/xumi
mkdir -p "$base"
git archive 728c782b Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$base"
cargo fetch --locked --manifest-path "$base/Cargo.toml" --target x86_64-unknown-linux-gnu
```

离线机器需要该修订的 Git 对象、本地 Rust 工具链和 Cargo 注册表缓存。Xumi 与库、示例按历史 `RIGHTS.md` 保留所有权利，限项目内部使用。依赖的版本和许可可在基线目录用 `cargo metadata --locked --offline --format-version 1 --filter-platform x86_64-unknown-linux-gnu` 逐项查看。37 个第三方包均含 MIT 选项，`unicode-ident` 另要求 Unicode-3.0。

## 固定结构与语言用法

每题一份 `Trial`，跨域题只换时钟日历，其余题用编译参数切换配置。Xumi 的惯用写法直接满足[公共合同](../README.md)，不另生成第二套电路。下表的状态为综合前声明或通道展开的位数。行数含注释和空行。

| 实现 | 状态与关键取舍 | 行数 | 分档步数 |
| --- | --- | ---: | --- |
| [FIFO](fifo.xum) | D×W 位移位槽加占用计数，先算弹出后的尾位。POLICY=1 等空位，2 允许满时替换 | 33 | 256、256、256 |
| [乘加](mac.xum) | 两个操作数的全积与 bias 分别符号扩展到 2W+2 位后相加。L×(W+3) 位流水，空泡也保存数据；旧库 XDelay 会把无效输出清零 | 24 | 256、256 |
| [仲裁](arb.xum) | N 位前缀掩码编码轮转起点，N 位独热锁保留受阻源。只在交付时更新起点 | 18 | 256、256 |
| [跨域](cdc.xum) | 原生 event_bridge 展开 14 位：请求和确认各 1 位，两端各 2 位释放、2 位观察对端、2 位传递翻转量 | 16 | 768×2 |
| [矩阵](array.xum) | 无状态。静态双循环逐项做两个 3×3 位无符号乘法，保留进位。手写拼接保证行优先、低项在低位 | 41 | 168、166 |
| [总线](bus.xum) | 8N 位寄存器，完整地址比较、接受才写或读清。公共核及外部应答寄存器另计 | 30 | 397、403 |

六题共 162 行 Xumi。[四路导出](build.sh) 27 行 shell，[原生核对](native.py) 79 行 Python，基线准备另计 17 行 shell。题内不导入标准库。旧版调用例单独验证：Blend 第 4、5 拍输出 160、162；Quantize 的 6 组期望均通过，其中 XNarrow 和 XExtend 的参数超出已声明的验证范围，编译器提示后继续执行；Slot 的签名可导出。

## 首轮记录

首版按 `8007db50` 的模型，先构建 FIFO、乘加并跑公共 SystemVerilog 检查，再补其余四题。12 档都首次导出四路成功，SystemVerilog 和原生解释器各通过 4,462 步，未出现首差或修复轮次。原生单钟 2,592 步检查首次复位后的沿前和沿后；纯组合 334 步每次取稳定值；多钟 1,536 步分成 3,072 个事件，每步先拉低两钟采样，随后同时施加该步时钟电平。原生脚本逐脚报告首差所在的配置、零基步号、采样相位、预期和实值。跨域结果限于数字事件，未验证物理亚稳态。

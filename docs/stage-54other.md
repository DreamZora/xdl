# 54e　独立接入 Xilinx XC7 的 LUT6

[新厂商包](../extensions/xilinx/xc7/package.toml)和[独立工程](../examples/stage54other/StatusMux.xum)在 `1000b72d` 单独提交。接入作者未参与通用接口设计，仅按 [54a 保留任务](stage-54contract.md)、[54c 绑定说明](stage-54bind.md)、[54 计划](stage-54.md)和公开样例使用命令行。接入没有修改编译器、解释器、工具分发、绑定实现或标准库。

四路状态选择的独立预期是 `active = (flags >> index) & 1`。普通 Xumi 用固定位置取位和条件嵌套实现。组合延迟为零拍，无状态。映射到一个 `LUT6`，`I0..I3` 顺序接 `flags[0..3]`，`I4..I5` 顺序接 `index[0..1]`，`O` 接 `active`。四种选择对应四组各 16 位的真值，按地址从小到大排列为 `AAAA`、`CCCC`、`F0F0` 和 `FF00`。

## 首次结果和复测

第一次调用 `bind --verify` 用的顶层端口名是 `channel`。命令退出 2，尚未进入物理验证。原诊断如下。

```text
E_BIND: E_COMPILE: examples/stage54other/StatusMux.xum:3:40: E_NAME: expected an identifier, got channel (reserved word). Try 'channel_data' and check callers of this port (end column 47)
```

仅把顶层声明和实际连接中的 `channel` 改成 `index`，原包即通过 64 组。首次编译器 SHA-256 为 `a3d660f4b5bfb0e6a8a45c5bc79ebdc0837aeb702bfec9aff0bd3fe9e1c61f12`。正式复测使用启用来源检查的同一份 release 编译和解释。[归档](../experiments/stage54other/results.json)含复测程序、外部模型与首次错误源码的摘要、逐路轨迹和故障位置。[脚本](../experiments/stage54other/__main__.py)在临时目录重建首次错误，检查相同诊断。

| 检查 | 观察 |
| --- | --- |
| 显式逻辑库和原始 Verilog | 解释器核对 64/64，直接生成的 Verilog 与绑定前的 `model.v` 逐字节一致 |
| 物理替换 | `StatusMux.pick` 唯一选中 `xilinx.xc7.mux`，`--verify` 穷举 64/64 |
| XC7 综合 | Yosys 0.52 执行 `synth_xilinx -family xc7 -flatten -noiopad`，顶层只有一个逻辑单元 `pick.physical`，类型 `LUT6`。从 JSON 顶层位编号核对全部七个端点和 64 位 INIT |
| 独立顶层回放 | Icarus 12.0 分别运行原始、绑定后和综合后 Verilog，各 64/64。后两者显式加载锁定的 Yosys `xilinx/cells_sim.v`，观察到 X 或 Z 即失败 |
| 单对错接 | 六个单比特输入的 15 种对调均由 `--verify` 定位到 `StatusMux.pick` 的 `E_SIM`。各自再关闭验证导出错误实现，独立回放均恰有 16/64 组偏离 |
| 两对错接 | 同时交换 `I1/I2` 与 `I4/I5`，数据和选择次序相互抵消。叶验证及综合后回放都通过 64/64，实际端点检查仍检出四根接错的线 |
| 恢复和隔离 | 切回原包的 `binding.json`、`model.v` 和 `bound.v` 逐字节一致。另把程序、通用工具、工程和包复制到含空格的目录，去掉实验目录及 PYTHONPATH，验证和解释仍各过 64/64 |

归档中地址为 `(index << 4) | flags`，从 0 开始。`verify_case` 单列绑定器的首错编号。例如交换 `I0/I1` 时，叶验证报告 `case=4 expected=1 actual=0`，独立顶层扫描的首错为地址 1。一次恢复检查恰跨过 `21465eb4`，`bound.v` 的源码注释新增行列 `1:8`，其摘要随之改变。固定该版本后重跑全套通过，仍保留逐字节检查。

## 从仓库根复测

使用 Python 3.11+、Icarus、Yosys 0.52 和显式指定的可信模型。归档环境用 `. target/p38/env.sh` 提供工具和 `XUMI_ICE_ROOT`。其他安装可直接设置 `cells`，摘要须与包声明一致。

```sh
cargo build --release --locked --bin xumi
cells="$XUMI_ICE_ROOT/share/yosys/xilinx/cells_sim.v"
work=$(mktemp -d)
python3 -m xumi_tools bind examples/stage54other/StatusMux.xum \
  --compiler target/release/xumi --extension extensions/xilinx/xc7 \
  --device xc7 --model "xilinx.xc7.mux=$cells" --verify --out "$work/bind"

python3 -m experiments.stage54other --compiler target/release/xumi \
  --cells "$cells" --out "$work/full"
python3 -m unittest discover -s experiments/stage54other -t .
```

完整复测约定输出目录尚未创建。可在 `full/good/xc7.json` 和 `full/compensated/xc7.json` 查看两种接线，在 `full/*.err` 查看 15 个首错。最后一行只检查归档。模型来自 Yosys 开源数字库，综合关闭 I/O 缓冲插入。未执行布局布线、器件时序、厂商工具或实板测试。

# 99　从仓库外构建两个工程

## 复制一套能修改的工程

将[四通道标定表](apps/calibrator/calibrator.xum)、[用户库](apps/calibrator/lib/)、[可选协议](../stage97/protocols/apb/README.md)和[自定义器件](cells/)放到同一个新目录。以下命令从仓库根开始。外部构建用 GNU Make、jq 和 cmp，工程中只需 Xumi 文件、显式依赖、ROM 与激励，无需 Python。

```bash
set -eu
export XUMI="$PWD/target/release/xumi"
d=experiments/stage99
app="$d/apps/calibrator"
work=$(mktemp -d)
cp "$d/Makefile" "$app"/{calibrator.xum,levels.hex,short.jsonl} "$work/"
cp -R "$app/lib" "$d/cells" "$work/"
cp -R experiments/stage97/protocols/apb/lib "$work/protocol"
cd "$work"
make record
make all sim
```

第 4 拍写入 5，第 7 拍读取地址 0，`prdata` 为 6。锁目录 `lock/` 原样保留，可带着输入一起搬迁。四份硬件、网表映射、器件绑定和签名在 `out/`。只用 `xumi` 解释同一组输入时可直接运行：

```bash
"$XUMI" calibrator.xum --library-root lib/1 --library-root protocol \
  --extension cells/1 --extension-lock lock/cells.lock \
  --image LEVELS=levels.hex --sim short.jsonl
```

`xumi` 原生检查扩展锁。额外的源码图和镜像由[外部构建](Makefile)比较，先用 `make verify` 检查完整输入。第二个例子是[分组流量台账](apps/ledger/README.md)，改用 `ledger.xum`、对应的 `lib/` 和激励，省去镜像，为每次 make 调用指定 `TOP=ledger`。

## 升级和回退

```bash
make LIB=2 CELL=2 LOCK=next record all
# 用旧预期试新版本，必须在第 7 拍沿前报告 E_MISMATCH。
if make LIB=2 CELL=2 LOCK=next sim; then exit 1; fi
make all sim
```

标定库 2 将加偏移改为减偏移，8 位回绕后地址 0 读出 252。这个错误说明新锁选中的电路改变了行为。要按原合同继续工作，最后一条命令使用库 1、器件 1 和原锁恢复结果。要接受新版，需改用该版的测试预期，通过 `VECTORS=文件` 交给 make。完整四种组合的独立判据见[标定](apps/calibrator/oracle.py)和[台账](apps/ledger/oracle.py)。

## 预先约定的核对方式

把两个独立用户的工程、各自的两版用户库、第 97 阶段的 [APB 端点](../stage97/protocols/apb/lib/io/endpoint.xum)和两版工程自定义器件复制到仓库外，保持源码与依赖分离。顶层只给出逻辑键，Make 提供显式根、扩展、镜像与锁。独立逐拍预期只取自各自的需求，不从任何仿真器读回。

- **标定表**　读出四通道换算结果。查外部 ROM、偏移更新、未完成与出错的写、复位。用户库改变换算方向，器件改变两项报警合并规则。
- **台账**　由另一位作者独立选择状态和更新规则，验证相同的外部集成约定。每个用户均须验证单换库、单换器件、全换和全退。
- **可重建性**　同一组输入连续重建，核对来源、显式引脚、四种逻辑产物及绑定双 RTL。独立运行时仅挂载工程输入、程序和基础运行库，核对四种输出、映射与逐拍结果。器件绑定只说明联结，另用可执行模型重放。
- **故障与恢复**　明确测试缺依赖、库冲突、同名扩展、访问私有成员、旧锁、同目录干扰、镜像错版和输出侵占候选目录。回退复用原锁，原始输出与行为必须可复现。

物理模型仅代表本例的自定义数字单元。协议子集、未保存编辑与波形定位各有独立观测边界。

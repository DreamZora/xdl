# 快速上手

先用交付方另行提供的 SHA-256 核对归档，再解到空目录。无需安装，以下命令的工作目录为解包根。核心程序和库目录可分别搬迁。README.md 还提供更多内包例子，适用范围见 SUPPORT.md。升级时先读 CHANGES.md 和 LIBRARIES.md。

```sh
./xdl --version
./xdl examples/blink/next.xdl -P CLK_HZ=6 --sim examples/blink/short.jsonl
./xdl examples/native/BlockFold.xdl --sim examples/native/short.jsonl
./xdl examples/std/MaskedPick.xdl --library-root stdlib --sim examples/std/MaskedPick.jsonl
./xdl examples/stage61/EventMeter.xdl --lib examples/stage61/Toggle.xdl \
  --timing examples/stage63/budgets.xdlt --emit timing
```

试着去掉第一条仿真命令的 `-P CLK_HZ=6`。第 4 个样本的 led 预期值将不再匹配，恢复后应有五个样本通过。下面新建练习并尝试把第二行的 a 改成 missing。诊断会给出使用位置。改回后导出四种产物。

```sh
printf 'module Probe(in a: bit, out z: bit) {\n    drive z = a\n}\n' > Probe.xdl
for kind in v sv rtlil gates; do ./xdl Probe.xdl --emit "$kind" -o "Probe.$kind"; done
```

## 建自己的库

```sh
mkdir -p libs/demo
printf 'library Logic { export Probe from "Probe.xdl" }\n' > libs/demo/logic.xdl
mv Probe.xdl libs/demo/
cat > Use.xdl <<'EOF'
import demo.logic as L
module Use(in a: bit, out z: bit) {
    inst p = L.Probe(a = a)
    drive z = p.z
}
EOF
./xdl Use.xdl --library-root libs --emit sv
```

## 使用本地扩展

```sh
pkg=examples/stage54bind/local
top=examples/stage54bind/Bank.xdl
./xdl --extension "$pkg" --emit extension-lock -o bank.lock
./xdl "$top" --extension "$pkg" --extension-lock bank.lock --sim examples/stage54bind/short.jsonl
./xdl "$top" --extension "$pkg" --extension-lock bank.lock --device lab --emit sv -o Bank.sv
./xdl "$top" --extension "$pkg" --extension-lock bank.lock --device lab --emit binding
```

LabReg 与 LabGate 是示例单元。行为模型随包放在 local 中，独立硬件仿真还需外部工具。修改模型后旧锁应被拒绝，确认变更后重新生成锁。

## 外部工具

需要可选工具时取得 release.json 指定修订的完整仓库，在仓库根阅读 README.md、docs/logical-project.md、docs/stage-14-editor.md 与 docs/stage-55.md。Python 工程工具使用 Python 3.12 或更新版本，`python3 -m xdl_tools catalog check --std --compiler "$kit/xdl"` 核对库目录。其中 `kit` 是解包根目录的绝对路径。另建 ORC 版可用 `LLVM_CONFIG=llvm-config-21 cargo build --locked --release --features llvm-orc`，运行时须保留 LLVM 21 共享库。独立仿真、综合与时序分别另需 Icarus、Yosys 和相应的目标包、模型与 EDA 工具，详见同一修订的复测命令。

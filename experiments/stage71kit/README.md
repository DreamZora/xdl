# 71a 跨构建试用包验收

从仓库根运行，使用可信的 Git 完整历史、Linux x86-64、Rust、Python 3.12+、GNU readelf、LLVM 21、Icarus、Yosys。验收的是 stage18 的原始本地包，外层分发资料另验。以调用方指定的修订为准，禁止从待测包推断预期版本或特性。

| 目标修订 | 必须通过 | 必须拒绝 |
| --- | --- | --- |
| `5df5423f` | 三项默认特性、全积、字段窗口 | BlockFold、复位预算 |
| `2d4fcd4f` | 四项默认特性、上述全积、BlockFold | 复位预算 |
| `cbead804` 和本次重建 | 提交的五项默认特性、上述全部样例、两根复位各控制 6 位 | 旧包清单、错配程序 |

每行比较包内静态程序、同修订动态默认程序和显式 ORC 程序。逐份核对版本、静态包自检、特性实际支持和引擎选择。全积使用原 65,536 组输入逐项比较，四种输出分别做综合前后回放。沿用 [51 的预期](../stage51/view.json)，保留历史摘要和原始失败。未运行、预期拒绝与完成回放分列。

在运行程序前检查受信修订、清单、完整成员、文件内容和独立构建凭据。反例包括特性错报、缺项、重复和多项，同数量的错换，版本和锁过期，跨修订引用，文件漏列、缺失、被替换或多出，重算清单后换程序。运行程序后还要发现新旧能力错配和引擎错置。校验只面向可信本机构建，独立凭据必须从打包过程保留或从可信来源取得，不能取自待测包。

## 复测

自选修订，从完整仓库的根目录运行。脚本启动时先固定修订，在新建的本地克隆中构建两个动态程序，使用同修订的 Git 对象重建静态包。验收器和测试台使用执行脚本的工作副本，保留其修订。五项配置需要包含同步复位预算示例。

```sh
python3 -m unittest discover -s experiments/stage71kit -t .
d=$(mktemp -d)
for rev in 5df5423f 2d4fcd4f cbead804 58b62fbe; do
  sh experiments/stage71kit/rebuild.sh "$rev" "$d/$rev"
done
new=$d/58b62fbe
old=$d/2d4fcd4f
python3 -m experiments.stage71kit.mismatch --revision 58b62fbe \
  --compiler "$new/default/release/xdl" --jit "$new/orc/release/xdl" \
  --kit "$new/kit.tar.gz" --receipt "$new/receipt.json" \
  --old-compiler "$old/default/release/xdl" --old-kit "$old/kit.tar.gz"
```

已有可信的同修订程序时，可以只构建静态包并直接验收。修订参数缺省为 HEAD。凭据必须独立保存。省略 `--receipt` 会从指定修订再做一次静态构建，逐包对照摘要，要求构建工具和目标环境能够复现原包。

```sh
d=$(mktemp -d)
rev=$(git rev-parse HEAD)
python3 -m experiments.stage18 --revision "$rev" --out "$d/kit.tar.gz" > "$d/receipt.json"
python3 -m experiments.stage51 --revision "$rev" --kit "$d/kit.tar.gz" \
  --receipt "$d/receipt.json" --compiler "$compiler" --jit "$jit" \
  --compare --json "$d/report.json"
```

报告保留原始内包、清单、三份程序、特性检测、全积输入、独立预期、各输出摘要及样本数。对照[本轮结果](../../docs/stage-71kit.md)时，分开记录构建差异与行为差异。签名与来源图的差异需要单独核查。

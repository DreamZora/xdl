# 73　独立编辑和配对回放的事前约定

以 72 静态版作为基线，交付时用待测程序对同一份独立答案做配对回放。只在相同规格、原始输入和隐藏验收下对比行为、错误定位和硬件代价。各题一份独立作答。两个版本重放同一作答只计一次。不推断相对编辑速度或人类效率。没有新增语义，不以这组小样本作为采纳依据。

- A 传感通道交换和叶端口改名，B 可停顿状态和标签对齐，C 无符号均值精度，D 两个独立时钟预算场景。均为本轮新工程，不从旧实验抽取答案。题目及起始文件在各目录，投放目录另含通用规则。先验旧工程能编译且不符合新要求，再投放。每题独立代理，不继承本次工作上下文。代理只读写指定目录，禁止编译、运行、搜索、查看他题或验收程序。首稿限时 300 秒。计时从首次读题前到保存后，用 date +%s%N 记录。记录首稿耗时、首次诊断及位置、修改范围、无关变化和修复次数。token 及独立思考用时不可见时列未测。
- 每题单独执行公开检查，验证目录权限范围、语法与公开接口。若公开检查失败，向同一代理返回首个诊断，最多 120 秒修复一次。首稿原样保存，无论对错均计入分母。不得将隐藏测试结果反馈给作答者。隐藏检查用独立模型验证输入、指向、时序预算和电路输出。A、C 含小宽度穷举和更宽参数，B 含反压、复位、空泡和替换，D 分别校验两份预算与硬件无变更。以 Yosys 通用综合前后对照每组硬件，记录触发器、单元与等宽或同接口的诊断漏检风险。记录工具实际等待时间。独立作答与自动批处理分开计时，未观测的交接延迟不填零。
- 排查已有 LSP 的 UTF-16、未保存文件、跨文件生成与特化、定位、关键字改名和旧诊断。独立复测绑定的扩展引脚和 RTL 名、位置与仿真差值。原四轮修改与 63 的复位题只回放，另列，不作为这轮新样本。运行既有验收命令的限定和不能验证的情况一并保留。

## 仓库根复测

[实测与边界](../../docs/stage-73.md)。本次 Linux x86-64 使用 Rust 1.99.0、Python 3.14.4、Icarus 12.0 和 Yosys 0.52。静态构建需 Git、tar、readelf 和锁定依赖。离线检查只需 Python 3.11+。完整配对需要与首稿初检相同的 72 基线程序。可以直接用 72 交付包解出的 `xumi`（SHA-256 前缀 `5011bb6b`），也可以从冻结修订重建。以下命令在仓库根同一 shell 执行。

```sh
set -e
python3 -m unittest discover -s experiments/stage73 -t .
cargo test --locked --test extension_scope --test extension_binding --test extension_session --test rtl_map --test map_cli
work=$(mktemp -d)
for rev in 508d14f1 1313455d
do
    mkdir "$work/$rev"
    python3 -m experiments.stage18 --revision "$rev" --out "$work/$rev.tar.gz"
    tar -xzf "$work/$rev.tar.gz" -C "$work/$rev"
done
base="$work/508d14f1/xumi"
candidate="$work/1313455d/xumi"
python3 -m experiments.stage73 --baseline "$base" --compiler "$candidate" --out "$work/pair" --compare
```

`--out` 只写新目录。可以替换候选路径复测。先校验首稿、记录的输入、初检程序和首次结果，再检验两版行为、每个首差、RTL 位置、综合工具版本和成本。两版相同的结果在 [results.json](results.json) 中存一份。候选程序摘要和本次测量时间随实跑保存，复核不要求耗时重复。单独查定位用 `python3 -m experiments.stage73.editor --compiler "$candidate"`，只对保留原坐标的旧版另加 `--legacy`。下列命令查询原生报告。

```sh
"$candidate" examples/stage54bind/Bank.xum --extension examples/stage54bind/local --device lab --emit binding
```

历史回放另需[第四轮历史补丁](../round4/README.md)、[第 63 阶段三角 Liberty](../../docs/stage-63edit.md)及 OpenSTA、[第 55 阶段数字模型](../../docs/stage-55eda.md)。先按各阶段说明准备 `XUMI_LIBERTY` 和 `XUMI_ICE_ROOT`。

```sh
python3 -m experiments.round4.build
for xumi in "$base" "$candidate"
do
    out=$(mktemp -d)
    XUMI_EDITOR_COMPILER="$xumi" python3 -m unittest discover -s experiments/editor -t .
    python3 -m experiments.stage52editor --compiler "$xumi" --compare
    python3 -m experiments.round4 --compiler "$xumi" > "$out/round4.json"
    diff -u experiments/round4/results.json "$out/round4.json"
    python3 -m experiments.round4.repair.score --compiler "$xumi" --verify
    python3 -m experiments.stage63edit --compiler "$xumi" --liberty "$XUMI_LIBERTY" --out "$out/63" --compare
done
python3 -m experiments.stage55eda --compiler "$candidate" --out "$work/eda" --compare
```

本轮的[投放程序](issue.py)仅在新目录创建题包。每题的 `TASK.md` 都附加相同的作答规则。[收卷程序](collect.py)只允许写入新的首稿或修复目录，现有封存结果不可覆盖。四份原稿均通过公开检查，未触发修复。再次分发已公开的问题无法增加独立样本数。

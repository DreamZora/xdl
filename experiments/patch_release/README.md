# 从源码复核 1.0.1 的四个附件

保留完整 Git 历史。验收脚本与记录使用主分支的发行验收提交，构建时才检出 `legacy_v1.0.1`。从仓库根运行。第一条命令从已提交的分项结果重新核算，第二条核对原发行附件。GitHub 发布已撤下；将 `dist` 设为保存了四个原附件的目录，或按下文重建。验证不执行归档中的程序。需要 Python 3.14 和 Git。

```sh
set -eu
python3 -m experiments.patch_release | cmp - experiments/patch_release/verification.json
python3 -m experiments.patch_release --verify-assets "$dist"
(cd "$dist" && sha256sum -c SHA256SUMS)
python3 -m unittest experiments.patch_release.test_record
```

外部校验不能只相信同一下载目录的校验表。程序摘要与标签目标应另从可信仓库确认。验证器核对本仓库冻结的修订、程序、文件清单、材料归档和分项记录。性能部分按实测返回判定，复算成功只表示记录相符。用户操作、对照组和风险线见[性能说明](../../docs/f62-verification.md)。

## 重建

下面的命令会构建两份实际安装、六配置矩阵，另在两个干净检出上分别用普通和静态程序运行全部 Python 测试。需要与[工程包构建](../patchkit/BUILD.md)相同的离线环境，以及 LLVM 21、Icarus 和 Yosys。目录必须足够容纳多份独立构建。只在可信本地副本中执行。

```sh
set -eu
rev=$(git rev-parse 'legacy_v1.0.1^{commit}')
work=$(mktemp -d)
for part in one/tree two/tree py-default py-static
do
    git clone --local --no-hardlinks --no-checkout . "$work/$part"
    git -C "$work/$part" checkout --detach "$rev"
done
for part in one two
do
    (cd "$work/$part/tree" && python3 -m experiments.patchkit --revision "$rev" --out "$work/$part/dist")
done
(cd "$work/one/tree" && python3 -m experiments.patch_matrix --run "$work/matrix" --cache "$work/cache")
cmp "$work/matrix/results.json" experiments/patch_matrix/results.json
for mode in default static
do
    root="$work/py-$mode"
    exe="$work/cache/default/release/xdl"
    if test "$mode" = static
    then
        exe="$work/one/dist/kit/xdl"
    fi
    mkdir -p "$root/target/release"
    cp "$exe" "$root/target/release/xdl"
    (cd "$root" && XDL="$exe" XDL_COMPILER="$exe" XDL_EDITOR_COMPILER="$exe" \
        python3 -m experiments.stage34 --compiler "$exe" --jobs 6 >"$work/$mode-python.log")
done
```

分别用两份实际程序按[配套材料重建说明](../release_bom/VERIFY.md)生成 `$work/materials` 和 `$work/materials-two`。要重跑独立检查，请分别按[库迁移](../../docs/patch-migration.md)、[实验库](../../docs/f54-fix.md)、[四工程与容量](../patch_systems/README.md)、[HX1K](../verified_ram/README.md)、[HX8K](../../docs/verified-system.md)、[初测](../f62verify/README.md)和[独立文件计时](../independent_replay/README.md)执行。实测时间会随环境变化，不得把新采样写回历史结果。只在其他重任务结束后进行计时。

最后从含本版验收记录的主分支执行下列命令。它会重读两个干净构建的输出、隔离命令、Python 分组和日志，并用仓库内已核对的实测记录生成四个附件。独立重跑的性能时间不参与还原已发行的附件。

```sh
python3 -m experiments.patch_release --stage "$work" "$work/assets"
python3 -m experiments.patch_release --verify-assets "$work/assets"
```

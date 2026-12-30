# 由外部构建器选择兼容的工程

以下示例把第三方依赖的获取和选版留在编译器外。包管理器交出两份带独立锁的目录，[构建脚本](build.sh)用 [project.toml](project.toml) 协商清单、锁、会话和诊断格式，检查两份工程后才安装。构建成功时，标准输出只有 SystemVerilog。失败时先读标准错误中的 `code` 和 `message`。

从仓库根执行，需要 POSIX shell、jq、当前的 `xdl`，准备示例另需本地 Git 标签 `v1.0.1` 和当前标准库。示例不下载依赖，也无需 Python。

```sh
set -eu
x=target/release/xdl
d=experiments/stage155
work=$(mktemp -d)
sh "$d/prepare.sh" "$work/pair"
old="$work/pair/old"
new="$work/pair/new"
"$x" project "$old/xdl.toml" --write-lock > "$work/old.json"
"$x" project "$new/xdl.toml" --write-lock > "$work/new.json"
sh "$d/build.sh" "$x" "$old" "$new" "$work/site" > "$work/LimitStage.sv"
"$x" compat rollback "$work/site"
"$x" project "$work/site/active/xdl.toml" --locked
```

[准备脚本](prepare.sh)取出 `v1.0.1` 的三组件库根、调用方和十拍激励。新版用[小写组件调用方](../stage103/delivery/examples/std/LimitStage.xdl)与当前根，保留相同的顶层 `LimitStage` 和激励。旧接口不是通过别名转接：两版分别使用 `XNarrow` 和 `narrow`，根与调用方要一起切换。换版时输入 128 饱和到 127，第 3 拍反压保持，第 4 拍接收负数且替换；第 8 拍复位取消旧项。十拍重放只证明这些样本。

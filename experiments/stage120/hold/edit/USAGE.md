# 本题工具

在仓库根执行 `source target/p38/env.sh`，后续命令均以仓库根为工作目录。将 `d` 指向分配给你的目录。允许使用系统 shell、Python 标准库、Icarus Verilog / vvp 和基线编译器，可直接在自己的目录运行和保存本题脚本、测试台。禁止读其他源码、解题资料或调用网络、其它会话。不要改动任何给定文件。在本目录下建立 `1/peak.xum` 保存首稿，公开回放需要修订时依次写 `2/peak.xum`、`3/peak.xum`，不覆盖旧稿。需要的脚本/测试台也存这里，用相对路径方便重跑。

基线编译器回放旧模型：

```sh
target/engineering/base "$d/peak.xum" --sim "$d/public.jsonl"
```

每行一个样本，sample 从 1 开始，before / after 为沿前和沿后输出。首拍复位前的值未知，before 为 null。末行是汇总。文件路径可改为稿件模型路径。

Icarus 可用 `iverilog -g2005 -s 你的测试台名 -o "$d/sim" "$d/peak.v" "$d/测试台.v"` 后 `vvp "$d/sim"`。先给输入再起上升沿，沿后待非阻塞赋值生效后取样。比较全部输出，包含第二拍起的沿前值。

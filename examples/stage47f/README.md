# 两个包共用一个格雷码库

从仓库根核对[工程锁](xumi.lock)，再运行[九拍向量](lanes.jsonl)：

```sh
target/release/xumi project examples/stage47f/xumi.toml --locked
```

[Left](left/Left.xum) 用 `import acme.codec`，叫它 `codec`；[Right](right/Right.xum) 用 `import acme.codec as gray`。两个包各自声明用户库根和标准库根，解析到同一个[公开组件](libs/acme/codec/lane.xum)，但各有自己的两级延迟。

[Twin](Twin.xum) 把低 W 位送左路，高 W 位送右路。`preview` 分别编码每路输入的低 P 位，不能从完整格雷码截取。`mirror` 与 `codes` 共用结果，不再重复例化。只有 `advance` 对应位置位才推进该路，`ready` 是延迟输出的有效标志。第 3 拍只推进左路，沿后 `ready=1`、`saved=255`；第 4 拍两路都停，结果保持。

换成每路 16 位、预览 7 位，直接生成 SystemVerilog：

```sh
d=examples/stage47f
target/release/xumi "$d/Twin.xum" --lib "$d/left/Left.xum" --lib "$d/right/Right.xum" \
  --library-root "$d/libs" --library-root stdlib -P W=16 -P P=7 --emit sv
```

`where P <= W` 拒绝超出输入宽度的预览。合法参数超出标准库的 `@verified` 范围只作提示。直接编译不验工程锁；有意修改依赖后，审阅来源与绑定，再用 `target/release/xumi project examples/stage47f/xumi.toml --write-lock` 更新锁。

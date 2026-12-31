# 在同一工程使用自建库和标准库

从仓库根运行三个独立顶层及其向量：

```sh
target/release/xumi project examples/imports/xumi.toml --matrix
```

| `--config` | 顶层 | 观察点 |
|---|---|---|
| `widen` | [Widen](Widen.xum) | 8 位补码 128 表示 −128；符号扩到 16 位为 65408。 |
| `alarms` | [AlarmPanel](AlarmPanel.xum) | 同拍确认和上报同一位时，上报优先。两路告警互不影响。 |
| `audio` | [AudioMeter](AudioMeter.xum) | 限幅值与标志共用一个类型化缓冲槽。下游停顿期间，告警等到真正交付才置位。 |

[清单](xumi.toml)显式指定本目录和标准库两个根。三个顶层的依赖图不同；单选时把 `--matrix` 换成 `--config audio` 等。默认的 8→16 位扩展和 10→8 位限幅可能提示 `N_UNVERIFIED_PARAMS`：参数合法，但超出对应标准库组件标注的验证组合。

[导入与来源查询](../../docs/import-usage.md) · [跨包复用与验锁](../stage47f/README.md)

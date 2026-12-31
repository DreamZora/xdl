# 用两笔写入识别流量计费版本

将分组长度依次写为 3 和 5，第二笔仅置 `crc_bad`。第 7 个上升沿之后，字节数和包数就能区分四种组合：

| 用户库 `meter.tariff` | 器件 1.0.0：两项均报错才拒绝 | 器件 2.0.0：任一报错即拒绝 |
| --- | --- | --- |
| 1：按字节 | 8 字节，2 包 | 3 字节，1 包 |
| 2：逐包向上取整到 4 字节 | 12 字节，2 包 | 4 字节，1 包 |

## 独立运行

从仓库根复制这组输入。切换到临时目录后只需 `xumi` 和基础运行库。

```sh
work=$(mktemp -d)
app=experiments/stage99/apps/ledger
cp target/release/xumi "$app/ledger.xum" "$app/short.jsonl" "$work/"
cp -R "$app/lib/1" "$work/user"
cp -R experiments/stage97/protocols/apb/lib "$work/protocol"
cp -R experiments/stage99/cells/1 "$work/device"
cd "$work"
./xumi ledger.xum --library-root user --library-root protocol --extension device --sim short.jsonl
```

预期末行包含 `"checked":49` 和 `"status":"ok"`。[short.jsonl](short.jsonl) 固定为用户库 1 与器件 1.0.0；其他组合使用 [oracle.py](oracle.py) 的 `vectors(library, device)`，两个参数分别取目录号 1 或 2。它保存成功入账的长度清单，逐拍重新计算计费字节数和包数。第 1 拍复位后开始核对，余下各拍同时检查沿前和沿后。

## 接口与副作用

[ledger](ledger.xum) 使用 4 位局部字节地址、32 位数据的 APB 子集。写 0 地址提交一个非零长度的分组；读 0 取计费字节数，读 4 取包数。其他访问、零长度写和器件拒绝的写在完成拍置 `pslverr`，不入账。读不受 `crc_bad` 和 `length_bad` 影响。

- [APB 端点](../../../stage97/protocols/apb/README.md) 的 `pready` 跟随 `ready_in`。从建立请求直到完成，保持请求及两个错误位稳定。等待拍不入账，只有成功完成的读才返回数据。
- 两个 32 位计数器按模 2³² 累加，直接输出到 `billed_bytes` 和 `packets`。计费和错误合并均为组合逻辑。第 29 拍写入 2³²−1，库 1 使累计值回绕，库 2 的计费量取整为 2³²，包数增加而字节计数保持不变。
- 高有效同步复位优先清空两项计数。第 36 拍让复位与等待后的就绪沿重合；此时忽略总线响应，复位释放后从空账重新开始。

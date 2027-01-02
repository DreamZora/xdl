# Cyclone V：从未压缩报文的字节追到具体选项

[试用器件数据](../experiments/stage194/targets/cv-options/device.toml)在[同一份外围和核心描述](stage-194-cv-periphery.md)上增加选项区和传输尾部。目标是用 Xumi 原生生成一份能交给独立读取程序的 **7,007,204 字节**观察件。该窗口未生成整片未用资源的必要设置，GPIO 电气行为和 CLKOUT 驱动极性没有定型，**不能下载到硬件**。

## 用同一份编制包改外围时钟

在仓库根运行。下例只用 Xumi 生成与读取，Mistral 用于后面的独立核对。

```sh
d=experiments/stage194/targets
p="$d/cv-periphery"
out=$(mktemp -d)
xumi device compile "$d/cv-options" --out "$out/device"
for shared in false true; do
    xumi implement "$p/periphery.xum" --lib "$d/cv-logic-link/crossing.xum" \
        --device-data "$out/device" --pins "$p/pins.json" --seed 1 \
        -P SHARED="$shared" --out "$out/$shared"
    xumi device inspect "$out/device" --image "$out/$shared/image.bit" \
        --bit 53852673 --bit 53851808 --bit 53846784
done
```

按[预登记判据](../experiments/stage194/targets/cv-options-plan.md)，三个坐标依次是未压缩标记、用户值最低位、CMUXCR 的第 5 路预选。原稿应为 `1 1 1`，共用 V11 后为 `1 1 0`。第三处在原来 PRAM 片段中的字节 38,788，前面多了 1,020 字节后，在完整文件中变为 **39,808**。选项和核心数据不应变化。

## 三个容易读错的位置

1. **选项区是转置的。** [条带 7 的位 8…39](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/opt-mux.txt#L1-L4)组成 32 位 JTAG 用户值。最低位在字节 164 的位 0，下一位在字节 168 的位 0。不能当成四个连续的字节。条带 6 的八位型号字段只保留 [se120b](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/models.txt) 的 `0x2d02` 中的 `02`，不能用来唯一识别板卡。
2. **长度不是总位数。** [未压缩形式的调整值是 2,437](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L267-L295)。总字节数乘八再减去它，得到 56,055,195。这个值分布在两条带上。这里的传输几何固定，只要位置数和页数不变，修改表内容就不改变长度。
3. **尾部校验各有范围。** 在字节 7,006,588 开始的 `ec 64` 段要校验前两字节和随后 188 个零；`ae fb` 段则从初值重新计算 10 字节。二者均为低字节先发的 CRC16/MODBUS。尾部 412 个全一字节不在它们的范围中。[压缩时另有编码](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L205-L265)，不能对压缩文件套这份声明。

## 怎样独立复查

手动 Actions 选 `validation=pir`。在同修订的 `cv-window.json`、`cv-bank/`、`cv-transport/` 与 `cv-periphery/` 生成完毕后运行：

```sh
bash experiments/stage194/targets/cv-options/check.sh target/release/xumi \
    "$RUNNER_TEMP/hardware/cv-options" "$RUNNER_TEMP/mistral"
```

[核对器](../experiments/stage194/targets/cv_options.py)先生成真实片内选源、跨区链路和 ALM 两种真值，再用固定修订的 `mistral-cv comp` 独立校对两组全局选项，`cycle` 从实际文件读取并重写，`diff` 查选项与外围变化的物理位置。查看 `profile-replay/cv-options/report.json` 中的 `deliveries`、`upstream_differences`、`rejections` 和 `restored`。

[外部读取器](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L44-L117)不负责逐段校验输入长度和校验码。只交给它长度与内容均符合本题预期的文件。坏标记、坏校验和截断用原生程序与独立解析器检查；重算校验后的错选项必须从还原的位值辨认。即使整份文件可以往返，这也只核对传输与受测电路的已知字段，不是 Quartus 或实板对照。

## 首轮读回为何只收到 39,388 字节

[Actions 53269129715](https://github.com/DreamZora/xumi/actions/runs/53269129715) 的 `d5680148` 产出了 7,007,204 字节的文件，但核对器只把前 43 页 PRAM 传给了 [`pages`](../experiments/stage194/targets/cv_periphery.py#L141)。该函数返回外围数据，入口却先要求 PRAM 和 CRAM 合计 **7,005,568 字节**。首份原稿在这里被拒，未进入 `mistral-cv cycle`，不能计入往返通过。

复查时，去掉 1,020 字节选项区和 616 字节尾部后的整个中段交给 `pages`。只有 [`unpack`](../experiments/stage194/targets/cv_transport.py#L69) 单独接收后面 6,966,180 字节的 CRAM。保留仅传 39,388 字节的反例，原长度判据不变。

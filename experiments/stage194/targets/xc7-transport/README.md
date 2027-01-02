# 从配置数据到可由 bitread 独立读回的报文

此处使用 [XC7A35T 的同一份器件数据](../xc7-combined/README.md)，只改描述的传输部分和修订。保留原三份电路和片内接脚。从仓库根：

```sh
d=experiments/stage194/targets
out=$(mktemp -d)
xumi device compile "$d/xc7-transport" --out "$out/device"
xumi implement "$d/xc7-transfer/key_filter.xum" --pins "$d/xc7-combined/key_filter.json" \
    --device-data "$out/device" --seed 1 --out "$out/filter"
xumi device inspect "$out/device" --image "$out/filter/image.bit" --bit 9526655 --bit 9523436
```

两行真值应依次为 0、1。交付 2,189,764 字节：前 60 字节含同步、命令和字数，之后是同一工程的 2,189,680 字节 FDRI 数据，末 24 字节为校验命令及值、DESYNC 和两个空操作。文件名沿用 `image.bit`，内容是原始大端命令字流，不含厂商容器。没有 START，没有完整外围、板级约束和速度角，**不得向硬件发送**。

[通用字段](../../../../docs/stage-191.md#一次连续写入校验每个字及其地址标签)中 `tag_shift=13`、`tag_bits=5` 截取实际的寄存器地址，依次为 IDCODE 12、FAR 1、CMD 4 和 FDRI 2。第一项写入在 RCRC 后。每次写帧数据都包含 ECC 和行尾填充字；每个命令头自身不进校验。复查[上游命令表](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/xc7series/command.h)和[寄存器编号](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration_register.h)。

手动 Actions 选 `validation=pir`。在同一运行的 `xc7-combined` 十个原始传输完成后，调用 `python3 -B -m experiments.stage194.targets.xc7_transport target/release/xumi "$RUNNER_TEMP/hardware/xc7-transport"`，接着执行[独立 bitread](../xray/README.md)。[原判据](../../../stage191/word-checks.md)分别检查实际电路、完整报文与上游解出的每一帧；不是向外部程序索取配置。

## 包含四个焊球的同一张物理图

`with-pads` 增加真实焊球和到达前一张表的路径，不重复声明那张表，也不要求改变物理脚顺序。直接从仓库根运行，输出到新目录：

```sh
d=experiments/stage194/targets
p="$d/xc7-transport/with-pads"
out=$(mktemp -d)
xumi device compile "$p" --out "$out/device"
xumi implement "$d/xc7-io/qualify.xum" --pins "$p/qualify.json" \
    --device-data "$out/device" --seed 1 --out "$out/pads"
xumi implement "$d/xc7-storage/line_store.xum" --pins "$p/line_store.json" \
    --device-data "$out/device" --seed 1 --image "DATA=$d/xc7-storage/sparse.hex" --out "$out/ram"
```

同一编制包也能按[原三种设计](../xc7-combined/README.md)交付，接脚文件改用本目录的 `with-pads/*.json`。其中 `qualify` 的接脚对应 CPG236 焊球，其他三份仅为片内端点。对照[原始判据](pads.md)和[独立反解](../xray/README.md)，不能把片内观察点引作板上接脚或使用这些不完整的配置启动器件。

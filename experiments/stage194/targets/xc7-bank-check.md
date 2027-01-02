# 怎样证明 5,408 帧没有错序

预登记基线 `80691479`，公开回归。问题是 [X-Ray 35T 地址表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1/part.json)中的未用列能否按原位传输。**全零帧调换位置后，长度、校验和电路都可以不变。** 因此分别检查编制包中的地址、实际字节的帧序、两瓦片的连接与行为。三者不能相互替代。

1. 按[字段位段](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/frame_address.cc#L17-L26)和[地址顺序](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/part.cc#L33-L65)，由上游独立列出 134 列的全部地址。对照编制结果每条记录的地址、分区和起始位。首地址由 0 改为仍唯一的 64 时，独立方须指出第一条差异；未同步原文的包还须被原生入口拒绝。
2. [段末补零](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration.h#L80-L105)只在六段末尾各两帧。对 2,189,680 字节载荷逐帧按大端 101 字核对 [ECC](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/ecc.cc#L17-L60)。截断一帧、破坏段间填充、只改校验须分别被独立方和原生读回拒绝。末个 BLOCK_RAM 实帧修改一位并修好 ECC，仍须查出越出投影的非零值。
3. 用原生 `implement` 分别读静态数据和编制包。复用[原过滤器预期](xc7-transfer-plan.md)，固定种子 1，保留值 8 → 9 → 8。每份从片内连接和真值独立重放 256 行并枚举 8 组未用脚电平。改动只限 `0x00400122` 和 `0x00400123` 的字 51 位 15 及相应校验。调换这两帧会保留校验，但应使原稿第 33 行出错。原生 `device inspect --image` 另查首尾位、修改位的值和传输状态。撤回后整份载荷逐字节恢复。
4. 另给隔离测试副本添加 **仅用于排序的标记**，不改器件数据原件，不用上游地址填编码表。按逻辑源序号从 1 起，在字 0 写序号并置最高位，在字 100 置最高位。所有实帧须读回本序号，末尾补帧仍须全零。交换首尾两帧即使 ECC 正确，也须在首帧被拒绝。该变体不计真实器件工程。

[省略零帧与复位依据](../../../docs/studies/pir-regressions.md#从上游问题到-xumi-判据)是这里的风险。芯内端点没有 I/O 组；零填充仅属测试输入，不表示器件复位值、完整外围或上电条件。载荷无配置命令，**不可烧写**。

GitHub Actions 在仓库根运行，使用 Linux 用户命名空间、bubblewrap、ldd、Git、Python 3.11+ 标准库和 curl；仅宿主机读取锁定的 X-Ray 数据。报告保留首差，原生调用各有独立子目录。

```sh
out=$(mktemp -d)/xc7-bank
python3 -B -m experiments.stage194.targets.xc7_bank target/release/xumi "$out"
cat "$out/report.json"
```

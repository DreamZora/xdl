# 片内时钟入口能不能移到其他逻辑块

2027-01-02 UTC，起点 `11df2ab2`。用[三处双接收端](lanes.md)的实际换轨观察，验证局部四位能否按普通逻辑区的位移搬迁。不是对整个时钟网络的假设；两处共享六位的字段可能随水平钟脊、列或区域而变，不能逐片复制。按[误把重名信号当作同一接法](../../../docs/studies/pir-regressions.md)与[移位和默认值失效](../tdroutes/coverage.md)分别核对。原分母仍是 156 份布局的 109,834 次非站点目的，另计旧稿中 9,163 次时钟分配缺口。重复同一入口的两个接收端不重计。

- 仅用 x2y3、x3y2、x19y30 的 z1、z2 各四份换轨对照，冻结每个四位组相对该逻辑块首张表的偏移、两种轨道电平。先要求三处完全一致；若不成立就保留差异并重查物理归属，不能混合跨位置投票。查全 2,450 块的所有推算位置与 470,400 个表位及显式寄存器属性、已知选择位是否相撞。原有选择码只作对照，保留相交的含义和计数。
- 验收只给预测进程 156 份 PNL、另 40 份显式 BUFG 的 PNL，其余试验在原基础上另列。对每一时钟终端追到 P34，检查 `gclkN → clk0/1 → clk_sZ → slice[Z].clk` 的完整通路和轨号，按实际使用的 M、L 入口分别预测。对比已有选择码，分开新增、已查及不适用。**未连接不算未启用**。不能把使用同名线的非时钟网算作时钟树。
- 冻结预测后再读 TD 镜像，对照每一位值。核对专用时钟覆盖两轨、两种半块及两个行界；用原生工具直接读取整机 TD 文件交叉复核。同一位置选错轨号、错半块、错用原来单一行界、遗漏一位与恢复要能检出；如果有一处错误就保留首次偏差并另列。原件和位号不上传。既不推断实际偏斜，也不改变未签核状态。

沿用[整机定位校准](../tdroutes/coverage.md#先否决不稳定解释再检查地址冲突)的 `coverage` 数组、原 156 份输入和 `0869eb99` 构建。传入[换轨样本](lanes.md)所在的两个私有目录。校准只挂载其中的 12 对 PNL 与位流，待测位流在生成查询之后才交给验收进程：

```bash
"${coverage[@]}" --challenge "$PRIVATE/owners" "$SERIAL" "$PRIVATE/switches" \
    --separate "$PRIVATE/selectors" --boundary "$PRIVATE/boundary" --new-designs "$PRIVATE/routing" \
    --review "$PRIVATE/grid-total" "$PRIVATE/ownership" --gaps --trees "$CLOCK_TEST" \
    --taps "$PRIVATE/split-load" "$PRIVATE/next-load" --out "$PRIVATE/taps"
```

# 94 与 103 的六题公共合同

从仓库根运行。每种语言在自己的目录提供 `sh experiments/stage94/<lang>/build.sh OUT`，将每档一个独立可综合设计写到 `OUT/<id>.sv`，顶层名 `Trial`，用下列具名端口，输入输出按无符号位串传输。Xumi 另接受环境变量 `XUMI94` 指定二进制并输出同名的 .v、.il、.gates.il。参数在编译期确定。外部依赖和缓存放在 target/stage94/ 下，构建不许串读其他语言实现。每位作者独立完成参数变化，并在本目录各自的语言说明中记录原始失败、定位、修复和实现成本。按两种用途分别报告：固定下述结构时对照电路，用惯用机制完成相同需求时允许本语言库和生成器，标明与固定结构的差异。

除 cdc、array 外，单钟输入 `clk,rst`，上升沿同步高复位，复位沿清零全部状态，不接受或交付。组合输出依赖当前状态和输入，不用 rst 额外屏蔽，所有变更读取旧值并同时生效。复位第一次采样前不查初值。每个输入步骤都查有效沿前和沿后，布尔端口 1 位，其余标位宽。数组的第 0 项放在最低位。

| id | 配置 | 引脚与行为 |
|---|---|---|
| fifo0、fifo1、fifo2 | (位宽 W, 深度 D, 满槽替换) = (8,2,否)、(17,3,否)、(17,3,是) | 入 `vi,di[W],ro` 出 `ri,vo,dout[W]`。D 槽移位队列，不直通，空时输出零。vo 为非空，ri 为未满或允许满槽替换且 ro 为真。vi & ri 入队，vo & ro 弹头；可同时发生。 |
| mac0、mac1 | (W,右移 S,级数 L) = (5,2,1)、(9,4,2) | 入 `en,vi,xa[W],xb[W],bias[2W+1]` 出 `vo,dout[W+2]`。补码全积加补码 bias，算术右移 S 取低 W+2 位，向负无穷取整。en 时移入结果和 vi，L 级每级存截断后的值和有效位，en=0 全部保持。无效时也查数据。 |
| arb0、arb1 | 路数 N = 2、5 | 入 `req[N],ro` 出 `grant[N]`。从指针起循环取第一个请求，独热或无请求时零。非零且 ro 时交付并将下次起点改为该路后一位，初始从 0 开始。非零受阻时锁定该源直到交付，请求者在交付前不撤回。 |
| cdc | 相同设计跑两套时钟日历 | 入 `clk_src,clk_dst,rst_n,vi,ro` 出 `ri,vo`。单槽翻转事件桥，两个上升沿域，共同异步低复位，断言立即清零。各域两沿释放，再各两沿观察对端释放，未启动不得握手。源握手翻转请求，目的两级同步后在请求与本地确认不同时有效，目的握手才更新确认，确认回源再经两级，源请求等于回传确认且已启动时就绪。同时沿只读旧值。 |
| array0、array1 | (R,C) = (4,4)、(3,5) | 纯组合，无时钟。入 `lhs[6R],rhs[6C],col[3]` 出 `partial[6RC],total[7RC],picked[7R],hit`。每项无符号 3 位，A 为 R×2、B 为 2×C，都是行优先。partial 为 A[r,0]×B[0,c]，total 为再加 A[r,1]×B[1,c] 的完整矩阵，均行优先。hit 表示 col<C，picked 为该列按行取值，越界为零。 |
| bus0、bus1 | (基字节地址 B, 端点数 N) = (32,2)、(64,3) | 入 `req,wr,addr[8],wd[8],allow` 出 `ack,err,rd[8],irq`。每端点保存一字节，仅命中 B+4i (0≤i<N)。ack=req & allow，err=ack 且未命中，rd 在已接受的命中读时为当前端点值，其余为零。命中且接受时写入 wd 或读后清零。irq 为所有端点非零之或。 |

处理器题以同一个多周期 RV32I 核的低字节数据总线连接参赛模块，按配置运行同一固件，保存应答至下一拍。观察真实访问、等待、读清、最终写回及中断请求线。独立总线激励另查无效地址。

注错按首差验收。FIFO 满槽替换漏接，仲裁受阻旋转或来源对调，乘加符号零扩展或标志错拍，跨域请求提前一级或重复，矩阵 B 布局错误、越界列别名或漏末项，窗口地址别名或写控制错接。独立模型只读取输入，不得读取任何候选输出作为答案。公开题用于回归，不能作为保留任务或独立 AI 效率统计。

基线为 `728c782b` 的 Xumi 和同修订库根，其他语言版本、许可证、依赖和重建命令随实现提交。本批功能测试允许并发，禁止由并行墙钟排速度名次。

## 复测完整矩阵

先按 [Xumi](xumi/README.md)、[Chisel](chisel/README.md)、[SpinalHDL](spinal/README.md)、[Veryl](veryl/README.md) 准备离线依赖。Python 3.10+、Icarus 12.0、Yosys 0.52、nextpnr-ice40 0.9-3 与 [HX8K 数据和模型](../../docs/verified-system.md)需在本机可用。若 Yosys 与 nextpnr 的安装根不是 `/usr`，把 `XUMI_ICE_ROOT` 指向含 `share/{nextpnr,yosys}` 的目录并安装 bubblewrap。以下目录须尚不存在。

```sh
python3 -m experiments.stage94 target/stage94/baseline
python3 -m experiments.stage94.hold_tail > target/stage94/holding.json
python3 -m experiments.stage94 target/stage94/candidate --compiler target/release/xumi
python3 -m experiments.stage94.review target/stage94/candidate/report.json
```

每次联合复测从源码重新生成四种实现。候选只替换 Xumi 程序，包括共同 CPU、原生解释和四种导出。两组均传入原题的库根，六题未导入库。每个输出根的 `report.json` 包含 4×12 档和[故障与恢复](README-faults.md)。[处理器与固件](cpu/README.md)只统计实时联调，不与独立总线轨迹相加。CLI 失败或任何断言不满足时中止，只有所有语言完成才生成总表。首次故障与比较结果见[第 94 阶段报告](../../docs/stage-94.md)。

[机械计时](measure/README.md)需要单独的测量窗口。

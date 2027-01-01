# 179 · 从端点取得载荷，逐段核验类型与来源

基线 `2006bbf611ee7723cc9726d88fe56b2218eee9e78e02ef5fb9eb57fb9b7be6ef`。旧 `chain.width` 声明按位数传递的无符号字，只能从独立合同和激励判断该字代表什么。用 [采集帧](frame/plan.md) 和 [分段写回](writeback/plan.md) 的手写版作两套公开对照，先固定下列输入、故障和恢复要求，再实现新入口。[硬件对照](hardware/plan.md)另核对四种格式的综合前后行为及 HX8K 成本。两题不抵扣预登记的保留工程或独立作答，不收录新的正式组件。

## 判据

1. 以显式端点 `payload = {"source":"producer.xum","port":"dst.data"}` 代替 `width`。源路径相对合同，无额外目录搜索；引用工程清单时按指定配置解析。没有源、找不到公开端口、同时给位宽与端点、将具名类型传给只接受字宽的段都要拒绝。原位宽入口继续按[169](../../docs/stage-169.md)验收。
2. 采集工程的 Reading 为 14 位，Patch 是 2×3 的两位元素；仲裁之前每路以及仲裁后的 RAM 队列都接收高一位为尾标的 Beat。顶层输入为低位在前的两项 Lanes，输出为 Beat，仲裁器实参为 Reading。独立改动生成结果：仅翻转 2×3 轴序、改符号、改字段名、把第 0 路的数据或反向就绪接到第 1 路。即使能编译且宽度相同，接线检查必须报告实际端点和原因。原源未动又改回时重新通过。固定下来的端点合同也须能离线拒绝同宽错接。
3. 在写回工程只扩宽标签，原路径必须失效。绕开邮箱传递有效位应拒绝跨域；反压槽改旁路应同时被接线合同和独立的 20 拍阻塞测试查出。分开验共用异步断言同步释放的跨域 FIFO 和两个独立同步复位的邮箱，不自动转换复位策略。
4. 追加单路和三路例子，核对具名数组、记录和枚举嵌套、最高位与宽载荷，类型参数只允许完整传递。把整个链改为使用别的同宽布局或换一档工程配置，不能靠仲裁器和所有消费者一起跟着改而漏检。新调用的错误返回非零和具体诊断，不能交付半份代码或代替调用方更换段。计划、生成和检查共用既有 `xumi wiring`，不借助脚本编译设计。

## 复查

从仓库根运行 `cargo test --locked --test wiring_typed --test wiring_chain --test wiring_cli --test wiring_stream`。构建和验证由 GitHub Actions 承担。端点的类型与接线合同不能代替独立的事务、时钟与硬件验证。

复验两类工程时传入普通版和静态 ORC 版绝对路径，硬件报告目录必须不存在：

```sh
python3 -B -m experiments.stage179.frame "$XUMI" --jit "$JIT"
python3 -B -m experiments.stage179.writeback "$XUMI" --jit "$JIT"
python3 -B -m experiments.stage179.hardware "$XUMI" "$RUNNER_TEMP/evidence/stage179"
```

前两项在隔离环境中使用原生命令，宿主只负责准备对照和核对事务。最后一项另需[外部 EDA 工具与器件模型](hardware/README.md)。[用户示例](../../docs/stage-179.md)只需要 Xumi、原输入和显式库根。

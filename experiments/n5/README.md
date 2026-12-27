# N5　真实工程对照预登记

按[第二个上游的验收条件](../../docs/npu-plan.md#第二轮怎样使用真实卷积工程)固定 [nvdla/hw](https://github.com/nvdla/hw/tree/1a65f1f5b48268accaa47c95f95c2601918be095) 的 `master` 修订 `1a65f1f5b48268accaa47c95f95c2601918be095`。只跑 [nv_small](https://github.com/nvdla/hw/blob/1a65f1f5b48268accaa47c95f95c2601918be095/spec/defs/nv_small.spec) 的原始 `dc_24x33x55_5x5x55x25_int8_0`，不用其他配置同名文件。输入、生成逻辑、工具与运行输出仅存于本地 `target/n5`。上游原始文件及派生物不随本仓库分发。

- [NVIDIA Open NVDLA License and Agreement v1.0](https://github.com/nvdla/hw/blob/1a65f1f5b48268accaa47c95f95c2601918be095/LICENSE) 第 1～4 节定义覆盖范围、授权和再分发要求。使用前核对协议全文，分发覆盖材料须随附协议、标示修改并保留相应声明。第三方依赖另核许可。此处以独立工具在外部目录构建，不取受限 DesignWare、VCS 或商业模型。
- [官方验证指南](https://nvdla.org/hw/v2/verif_guide.html)给出该用例的 nvdla_utb 调用。[环境指南](https://nvdla.org/hw/v2/environment_setup_guide.html)说明无 DesignWare 的生成选项。优先采用同修订自带的 Verilator 路径，分开记录 UVM、C 模型、原始 RTL、适配与替代项。生成失败、工具退出、超时均不能记为功能通过。
- 使用配置中的实际写寄存器序列、特征和权重字节。固定 8×8 原子 MAC、32 个缓冲银行、8 字节原子、64 位主存口。完成以 SDP 中断及原始 `0x80000000` 起 `0x6000` 字节 CRC `0x3d870ff3` 为判据。留存地址、握手、有效数据、响应和完成的拍级轨迹，独立核对输出与输入保护区。
- 先锁定未经替换的上游路径，按实际模块接口捕获激励与结果，再试分段 XDL 复测或替换。用地址、掩码及末通道反例核对首差与漏检。逐项报告是否在整机重新接入。未覆盖模块和工具留空，不以独立片段或缩小阵列签收整条路径。

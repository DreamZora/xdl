仅修改 `dispatch.xum`。保留原有模块名、参数、端口、时钟、复位和注释合同。所有连线和组合绑定写在 next 与 drive 之前。
- bit 是一位逻辑，uint[W] 是 W 位无符号字。`bit_at(x, 0)` 取最低位，`slice(x, 2 * W - 1, W)` 取高 W 位，`cat(hi, lo)` 拼接。`!` 非、`&` 与、`|` 或，`c ? a : b` 选择。无效数据用 0。
- 时序块内可定义 `reg pending: bit = 0`、`let value = token`。每个寄存器写唯一 `next pending = ...`，按沿前状态同时更新；reset high(rst) 同步复位优先。每个端口唯一 `drive first = ...`。代码无分号。

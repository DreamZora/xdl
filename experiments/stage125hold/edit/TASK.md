将报告缓存记录从高位到低位的 tag:uint[2]、value:uint[5] 升级为 tag:uint[3]、fault:bit、value:uint[5]，按此顺序紧排共 9 位。
在顶层增加输出 alert:bit。当且仅当当前输出有效、其 fault 为 1 且 tag 不为 0 时，alert 为 1。暂停时继续显示；复位沿后清零。存储、接收、交付与所有现有端口名保持不变；不得增加周期、其他引脚或额外状态。满时同沿换入仍须先交付旧项。
只允许改 report.xum 与 save.xum。沿用本臂原来的接口与载荷表示，不把具名类型改成位串，不以额外类型替换位串。不改变已有 source/sink 和 connect 方向、时钟或复位方式。
语法：out alert: bit 可在顶层头部端口列表末尾声明；在当前 sync 块的 connect 之后可 let item = buffer.b.item，再 drive alert = ...。可读 buffer.b.valid。记录用 item.field 读；uint 用 bit_at(item, 5) 和 slice(item, 8, 6)。位逻辑 & | !，比较 != 0。注意 let/inst/connect 都在 drive 之前。字段声明用逗号分隔。
独立作答，每稿只交两份 xumi。不能查看其他文件。不允许在本地自行编译。主试仅反馈本稿的公开编译错误，编译通过即收卷，最多三稿、累计不超过 15 分钟。隐藏判据不反馈。

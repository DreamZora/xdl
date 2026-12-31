# 修正证件发布器

模块 `badge` 原来在每个非复位上升沿采样 token、granted 和 status，一拍后同时输出 issue、grant、board。新版要求 **issue 和 grant 恰好两级，board 仍然一级**。所有有效沿都采样，不以 granted 门控 token。高电平同步复位沿清空全部状态。有人已改过草稿 draft.xum，但没有完成；以 old.xum 为原规格参考。保留模块名、参数、接口、原有三级寄存器和草稿的 security 寄存器。只改 answer.xum（已初始化为 draft.xum），确保新增状态量比原版多 W+1 位；不能硬编码宽度、加端口或改其他文件。

只允许阅读本目录给定的 old.xum、draft.xum、answer.xum、task.md 与本任务说明。可使用本目录给定编译器 `./xumi` 的 `--emit ir`，不可运行仿真或读取其他材料。请先按本臂指定入口对 old 与 draft 做检查，给出差异和修正，写入首稿后即停下，由评分方检查。15 分钟上限，编译被拒最多两次修复，不提供隐藏反馈。

`reg name: bit = 0` 新增单比特寄存器，位于所有 next 之前；每个寄存器均须给出一次 `next name = expr`，表达式读取旧状态。`drive outpin = q` 直接连接输出。位宽不同的信号不能自动转换。

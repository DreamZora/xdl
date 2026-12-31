# 仪表要显示距门限的差额

仅改 sensor.xum 的仪表输出。保留端口、参数及全部既有声明、实例、寄存器、更新、注释和其他输出，不能新增状态或延迟。原来 gauge 原样显示 peak（寄存器 best）。新要求：每次观察 gauge 都使用当前 best 和当前输入 bound，包括停采和清空；MODE=1 显示两者的绝对差，MODE=2 只显示超出门限的量，不超过时为零。原有 alarm、odd 不变。W 是任意正整数。

新增一个名为 panel 的 separation 实例，不要自己重写差值运算。用静态 if/else 选择该实例输出，在分支内用同名局部 let 绑定显示值，用它替换原有的 drive gauge。保持给定的语句组织方式：

- explicit：仅在第一条 next 前加入新绑定，另替换 drive gauge 一行；其余不改。
- interleaved：仅以新增绑定和新输出原地替换 drive gauge 一行（已有输出后）；其余不改。

提交每份稿件后以同一个程序运行 sensor.xum --lib separation.xum --sim public.jsonl。每组 15 分钟，首次公开通过就停止，至多再修正两次。

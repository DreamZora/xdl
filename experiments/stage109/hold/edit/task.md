归档接口新增“批量持久化”。请更新验证端的旧检查：“record_in 之后下一拍 seen 高”。新检查仅针对 accepted（非 record_in）：每一拍沿前 accepted=1，须在之后第 1 到第 3 拍（含端点）至少有一次沿前 saved=1。一次保存可以满足所有更早且仍等待的批次，不能满足同拍新接收；连续 accepted 表示多个义务。同步高复位优先，取消未完成义务，并屏蔽该拍新接收和保存。首拍复位。只读原有 archive.xum 和合法二态输入。能区分未触发、有待响应、已按时完成、复位取消、违约；给出首次违约的沿前拍号（1 起）。不得依赖存储最终会就绪。只改验证，不改硬件。
保留 monitor(command, inputs) 接口。command 为 Xumi 解释器及源码路径列表；inputs 为无外层包装、以复位开始的完整合法二态输入字典列表。返回 dict，额外键忽略。要求：
- status：counterexample（首错停止）；否则按优先级 pending（末尾尚有等待）、not_triggered（从未接收）、unobserved（有接收但全部被复位取消）、sampled（其他）。
- first：无错为 None；违约时为含 triggered_at（最早超时的触发拍号）、sample（首差拍号）、phase="before" 的字典。
- triggered、fulfilled、cancelled 分别为累计接收、已满足、复位取消的义务数；pending 为未完成的触发拍号列表，按先后。若首错，以上四项截至首错拍之前。
只提交 answer.py，首稿先保存为 draft.py 并复制给 answer.py。运行公开检查后如有错，允许至多两轮修改，每轮前留存当时答卷。修订和首次诊断在交卷时简述；禁止读取任何隐藏测试。

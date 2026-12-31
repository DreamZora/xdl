打印队列支持退回重试和整批作废。请修改旧的验证器：原先每次 submit 后都要按序收到 printed，编号直接使用 number 和 ticket。现在以电路实际引脚为准：

* 每个上升沿前 submit 与 available 同为 1，按当拍 issued（不是 number）接单。printed 与 final_copy 同为 1 时按 ticket 核销最早一张未核销的单。编号可重复，每次核销只消耗一张。先核销再接单；空队同拍接单也不能核销。
* 同步高复位 rst 或作废 purge 优先于一切，取消当前所有未核销的单，不处理该拍其他业务。输入首拍复位。不能假设后续一定打印，也没有超时限制。
* 保留 monitor(command, inputs)。command 指向 Xumi 编译器及只读的 print_jobs.xum，inputs 是完整、合法、二态的输入字典列表（无外层包装和时钟脚）。运行真实电路，按沿前值判断，不改硬件、不根据题面重算输出。

返回字典，额外键忽略：

* status 首错为 counterexample；否则按优先级 pending（末尾仍有待核销）、not_triggered（从未接单）、unobserved（有接单但全部作废或复位）、sampled（其他）。
* first 无错为 None；否则为含 sample（首错拍号，首拍算 1）、phase="before"、expected（队头编号，空队为 None）、actual（实际 ticket）的字典。
* accepted、delivered、cancelled 是累计接单、成功核销和取消单数，pending 是剩余编号列表（按队序），peak 是未核销单数峰值。均只计算完整处理的拍，首错拍及之后不计。

只提交 answer.py。首稿先存 draft.py，再原样复制给 answer.py。运行公开检查，若失败允许至多两轮修订，每次修订前留存当时答卷。简述用过的资料、首次诊断和修订；不得读取隐藏验收或其他答案。
